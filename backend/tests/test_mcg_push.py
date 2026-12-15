"""
Tests for the chunked Orange push in attendance_report_modv8_1.py.

Run from the repository root (-B keeps the tracked backend/__pycache__ as is):

    python -B -m unittest discover -s backend/tests -v

The fake connections follow pymssql: a connection starts inside BEGIN TRAN,
and after SQL Server rolls a transaction back by itself (a deadlock victim),
later statements commit on their own until COMMIT fails with error 3902. That
is what happened to the 2026-12-15 catch-up push.
"""

import contextlib
import io
import logging
import os
import re
import sys
import unittest
from datetime import datetime, timedelta
from unittest import mock

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import attendance_report_modv8_1 as att  # noqa: E402


def setUpModule():
    logging.disable(logging.CRITICAL)


def tearDownModule():
    logging.disable(logging.NOTSET)


class SqlError(Exception):
    """Shaped like pymssql's errors: args are (number, message bytes)."""


def deadlock():
    return SqlError(
        1205,
        b"Transaction (Process ID 59) was deadlocked on lock resources with another process and has been "
        b"chosen as the deadlock victim. Rerun the transaction.DB-Lib error message 20018, severity 13:\n"
        b"General SQL Server error: Check messages from the SQL Server\n",
    )


def truncation():
    return SqlError(
        2628,
        b"String or binary data would be truncated in table 'ORANGE-PROD.dbo.mcg_clocking_tbl', column "
        b"'terminal_id'.DB-Lib error message 20018, severity 16:\n"
        b"General SQL Server error: Check messages from the SQL Server\n",
    )


def connection_lost():
    return SqlError(20047, b"DB-Lib error message 20047, severity 9:\nDBPROCESS is dead or not enabled\n")


def make_rows(n, start_id=1000):
    rows = []
    for i in range(n):
        tr = datetime(2026, 12, 15, 6, 0, 0) + timedelta(minutes=i)
        rows.append({
            'ID': start_id + i,
            'StaffNo': f"MTI{i:06d}",
            'Transaction Date Time': tr,
            'Transaction Date': tr.date(),
            'TrController': 'FR-CCP Office 1 Temp',
            'ClockEvent': 'Clock In' if i % 2 == 0 else 'Clock Out',
            'UnitNo': 'U1',
        })
    return rows


def key_of(row):
    function_key = 0 if row['ClockEvent'] == 'Clock In' else 1
    return (str(row['StaffNo']), row['Transaction Date Time'].strftime('%Y-%m-%d %H:%M:%S'), function_key)


class FakeOrange(object):
    """ORANGE mcg_clocking_tbl behind a pymssql-like connection."""

    def __init__(self, existing=()):
        self.committed = list(existing)  # a list, so a duplicate insert would show
        self.uncommitted = []
        self.autocommitted = []
        self.trancount = 1
        self.dead = False
        self.commits = 0
        self.insert_actions = {}  # StaffNo -> actions for its next INSERTs: exception, "die" or None
        self.fail_commit_number = None  # this commit (1-based) raises

    def visible(self):
        return self.committed + self.uncommitted

    def cursor(self, as_dict=False):
        return FakeOrangeCursor(self)

    def commit(self):
        if self.dead:
            raise connection_lost()
        if self.fail_commit_number == self.commits + 1:
            self.fail_commit_number = None
            raise SqlError(20006, b"DB-Lib error message 20006, severity 9:\nWrite to the server failed\n")
        if self.trancount == 0:
            raise SqlError(3902, b"The COMMIT TRANSACTION request has no corresponding BEGIN TRANSACTION.")
        self.committed.extend(self.uncommitted)
        self.uncommitted = []
        self.commits += 1

    def rollback(self):
        if self.dead:
            raise connection_lost()
        self.uncommitted = []
        self.trancount = 1

    def close(self):
        pass


class FakeOrangeCursor(object):
    def __init__(self, db):
        self.db = db
        self.result = None

    def execute(self, sql, params=()):
        db = self.db
        if db.dead:
            raise connection_lost()
        if "@@TRANCOUNT" in sql:
            self.result = (db.trancount, 1 if db.trancount > 0 else 0)
        elif sql.strip().startswith("SELECT TOP 1 1 FROM dbo.mcg_clocking_tbl"):
            self.result = (1,) if tuple(params) in db.visible() else None
        elif "INSERT INTO dbo.mcg_clocking_tbl" in sql:
            key = (params[1], params[5], params[4])
            actions = db.insert_actions.get(params[1])
            action = actions.pop(0) if actions else None
            if action == "die":
                db.dead = True
                raise connection_lost()
            if action is not None:
                if att._sql_error_number(action) == 1205:
                    db.uncommitted = []
                    db.trancount = 0
                raise action
            if db.trancount > 0:
                db.uncommitted.append(key)
            else:
                db.committed.append(key)
                db.autocommitted.append(key)
        else:
            raise AssertionError(f"unexpected Orange SQL: {sql}")

    def fetchone(self):
        return self.result

    def close(self):
        pass


class FakeEmployee(object):
    """EmployeeWorkflow tblAttendanceReport marks; checks Orange has every row it marks."""

    def __init__(self, orange, rows, pending_rows=None):
        self.orange = orange
        self.key_by_id = {row['ID']: key_of(row) for row in rows}
        self.pending_rows = pending_rows or []  # what the push's SELECT returns
        self.marked = []
        self.uncommitted = []
        self.updates = 0
        self.fail_update_number = None
        self.closed = False

    def cursor(self, as_dict=False):
        return FakeEmployeeCursor(self)

    def commit(self):
        self.marked.extend(self.uncommitted)
        self.uncommitted = []

    def rollback(self):
        self.uncommitted = []

    def close(self):
        self.closed = True


class FakeEmployeeCursor(object):
    def __init__(self, db):
        self.db = db
        self.rows = []

    def execute(self, sql, params=()):
        db = self.db
        if sql.startswith("UPDATE dbo.tblAttendanceReport SET Processed = 1"):
            db.updates += 1
            if db.fail_update_number == db.updates:
                raise deadlock()
            for row_id in params:
                if db.key_by_id[row_id] not in db.orange.committed:
                    raise AssertionError(f"ID {row_id} marked before its Orange row was committed")
            db.uncommitted.extend(params)
        elif "SELECT TOP" in sql and "FROM dbo.tblAttendanceReport" in sql:
            self.rows = list(db.pending_rows)
        else:
            raise AssertionError(f"unexpected EmployeeWorkflow SQL: {sql}")

    def fetchall(self):
        return self.rows

    def close(self):
        pass


def ids(rows):
    return [row['ID'] for row in rows]


class PushRowsToMcgTest(unittest.TestCase):
    def setUp(self):
        sleep_patch = mock.patch.object(att, "sleep")
        self.sleep = sleep_patch.start()
        self.addCleanup(sleep_patch.stop)

    def push(self, orange, employee, rows, chunk_rows=10):
        return att._push_rows_to_mcg(orange, employee, rows, chunk_rows=chunk_rows)

    def test_commits_each_chunk_in_orange_before_marking_it(self):
        rows = make_rows(25)
        orange = FakeOrange()
        employee = FakeEmployee(orange, rows)

        result = self.push(orange, employee, rows)

        self.assertEqual(orange.commits, 3)
        self.assertEqual(orange.committed, [key_of(r) for r in rows])
        self.assertEqual(employee.marked, ids(rows))
        self.assertEqual(employee.updates, 3)
        self.assertEqual((result.pushed, result.inserted, result.already_in_orange, result.pending), (25, 25, 0, 0))

    def test_rows_already_in_orange_are_only_marked(self):
        rows = make_rows(30)
        orange = FakeOrange(existing=[key_of(r) for r in rows[:10]])
        employee = FakeEmployee(orange, rows)

        result = self.push(orange, employee, rows)

        self.assertEqual(sorted(orange.committed), sorted(key_of(r) for r in rows))
        self.assertEqual((result.inserted, result.already_in_orange), (20, 10))
        self.assertEqual(employee.marked, ids(rows))

    def test_deadlocked_chunk_runs_again(self):
        rows = make_rows(30)
        orange = FakeOrange()
        orange.insert_actions[rows[15]['StaffNo']] = [deadlock()]
        employee = FakeEmployee(orange, rows)

        result = self.push(orange, employee, rows)

        self.assertEqual(result.deadlock_retries, 1)
        self.assertEqual(sorted(orange.committed), sorted(key_of(r) for r in rows))
        self.assertEqual(orange.autocommitted, [])
        self.assertEqual(employee.marked, ids(rows))
        self.sleep.assert_called_once_with(2)

    def test_lasting_deadlock_stops_the_push_without_rows_slipping_through(self):
        # 2026-12-15: after the deadlock the old push kept inserting, each row
        # committing on its own, and then lost every mark when COMMIT failed.
        rows = make_rows(30)
        orange = FakeOrange()
        orange.insert_actions[rows[15]['StaffNo']] = [deadlock(), deadlock(), deadlock()]
        employee = FakeEmployee(orange, rows)

        with self.assertRaises(att.MCGPushError) as caught:
            self.push(orange, employee, rows)

        error = caught.exception
        self.assertTrue(error.aborted)
        self.assertEqual(ids(error.result.pushed_rows), ids(rows[:10]))
        self.assertEqual(orange.committed, [key_of(r) for r in rows[:10]])
        self.assertEqual(orange.autocommitted, [])
        self.assertEqual(employee.marked, ids(rows[:10]))
        self.assertEqual(error.result.deadlock_retries, 2)
        self.assertIn("rows 11-20", str(error))
        self.assertIn("error 1205: Transaction (Process ID 59) was deadlocked", str(error))
        self.assertIn("The other 20 rows stay pending", str(error))

    def test_failing_row_is_left_pending_and_the_rest_is_pushed(self):
        rows = make_rows(30)
        orange = FakeOrange()
        orange.insert_actions[rows[12]['StaffNo']] = [truncation()]
        employee = FakeEmployee(orange, rows)

        with self.assertRaises(att.MCGPushError) as caught:
            self.push(orange, employee, rows)

        error = caught.exception
        self.assertFalse(error.aborted)
        expected = [r for r in rows if r is not rows[12]]
        self.assertEqual(ids(error.result.pushed_rows), ids(expected))
        self.assertEqual(orange.committed, [key_of(r) for r in expected])
        self.assertEqual(employee.marked, ids(expected))
        self.assertEqual([row['ID'] for row, _ in error.result.failed], [rows[12]['ID']])
        self.assertIn(f"ID {rows[12]['ID']}", str(error))
        self.assertIn("error 2628: String or binary data would be truncated", str(error))

    def test_lost_connection_stops_the_push(self):
        rows = make_rows(30)
        orange = FakeOrange()
        orange.insert_actions[rows[25]['StaffNo']] = ["die"]
        employee = FakeEmployee(orange, rows)

        with self.assertRaises(att.MCGPushError) as caught:
            self.push(orange, employee, rows)

        self.assertTrue(caught.exception.aborted)
        self.assertEqual(orange.committed, [key_of(r) for r in rows[:20]])
        self.assertEqual(employee.marked, ids(rows[:20]))
        self.assertIn("rows 21-30", str(caught.exception))

    def test_failed_orange_commit_marks_nothing_of_that_chunk(self):
        rows = make_rows(30)
        orange = FakeOrange()
        orange.fail_commit_number = 2
        employee = FakeEmployee(orange, rows)

        with self.assertRaises(att.MCGPushError) as caught:
            self.push(orange, employee, rows)

        self.assertTrue(caught.exception.aborted)
        self.assertEqual(orange.committed, [key_of(r) for r in rows[:10]])
        self.assertEqual(employee.marked, ids(rows[:10]))
        self.assertIn("committing rows 11-20 to Orange failed", str(caught.exception))

    def test_failed_marking_is_repaired_by_the_next_push_without_duplicates(self):
        rows = make_rows(20)
        orange = FakeOrange()
        employee = FakeEmployee(orange, rows)
        employee.fail_update_number = 2

        with self.assertRaises(att.MCGPushError) as caught:
            self.push(orange, employee, rows)

        self.assertTrue(caught.exception.aborted)
        self.assertEqual(orange.committed, [key_of(r) for r in rows])
        self.assertEqual(employee.marked, ids(rows[:10]))
        self.assertIn("are in Orange, but marking them Processed failed", str(caught.exception))

        retry = self.push(orange, employee, rows[10:])

        self.assertEqual((retry.inserted, retry.already_in_orange), (0, 10))
        self.assertEqual(orange.committed, [key_of(r) for r in rows])
        self.assertEqual(employee.marked, ids(rows))


class HelpersTest(unittest.TestCase):
    def test_describe_db_error(self):
        self.assertEqual(
            att._describe_db_error(deadlock()),
            "error 1205: Transaction (Process ID 59) was deadlocked on lock resources with another process "
            "and has been chosen as the deadlock victim. Rerun the transaction.",
        )
        unreachable = SqlError(
            20009,
            b"DB-Lib error message 20009, severity 9:\nUnable to connect: Adaptive Server is unavailable or "
            b"does not exist (10.1.1.75)\nNet-Lib error during Connection refused (111)\n",
        )
        self.assertEqual(
            att._describe_db_error(unreachable),
            "error 20009: Unable to connect: Adaptive Server is unavailable or does not exist (10.1.1.75)",
        )
        # Text of the pymssql error seen on 2026-12-15 and again in a probe on a temp table.
        commit_after_lost_transaction = Exception(
            "Cannot commit transaction: (3902, b'The COMMIT TRANSACTION request has no corresponding BEGIN "
            "TRANSACTION.DB-Lib error message 20018, severity 16:\\nGeneral SQL Server error: Check messages "
            "from the SQL Server\\n')"
        )
        self.assertEqual(
            att._describe_db_error(commit_after_lost_transaction),
            "Cannot commit transaction: error 3902: The COMMIT TRANSACTION request has no corresponding "
            "BEGIN TRANSACTION.",
        )
        self.assertEqual(att._describe_db_error(ValueError("boom")), "ValueError: boom")

    def test_transaction_alive(self):
        def conn(answer):
            cursor = mock.Mock()
            if isinstance(answer, Exception):
                cursor.execute.side_effect = answer
            cursor.fetchone.return_value = answer
            return mock.Mock(cursor=mock.Mock(return_value=cursor))

        self.assertTrue(att._transaction_alive(conn((1, 1))))
        self.assertFalse(att._transaction_alive(conn((0, 0))))
        self.assertFalse(att._transaction_alive(conn((1, -1))))
        self.assertFalse(att._transaction_alive(conn(connection_lost())))

    def test_chunk_rows_setting(self):
        for raw, expected in ((None, 100), ("", 100), ("abc", 100), ("25", 25), ("0", 1), ("50000", 1000)):
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("ATTENDANCE_PUSH_CHUNK_ROWS", None)
                if raw is not None:
                    os.environ["ATTENDANCE_PUSH_CHUNK_ROWS"] = raw
                self.assertEqual(att._push_chunk_rows(), expected, raw)


class SaveAutoPushStateTest(unittest.TestCase):
    def save(self, error, slot_done=None):
        saved = []
        with mock.patch.object(att, "connect_data_employee", return_value=mock.Mock()), \
                mock.patch.object(att, "ensure_attendance_job_state_table"), \
                mock.patch.object(att, "load_attendance_job_state", return_value={"LastProcessedCardNo": "2026-12-15T12"}), \
                mock.patch.object(att, "save_attendance_job_state", side_effect=lambda *a: saved.append(a)):
            att.save_auto_push_state({}, "2026-12-16T00", error, slot_done=slot_done)
        _conn, job, _dt, slot, _run_at, last_error = saved[0]
        return job, slot, last_error

    def test_success_moves_to_the_new_slot(self):
        self.assertEqual(self.save(None), ("mcg_push_v1", "2026-12-16T00", None))

    def test_error_keeps_the_previous_slot(self):
        self.assertEqual(self.save("lost"), ("mcg_push_v1", "2026-12-15T12", "lost"))

    def test_done_slot_with_error_records_both(self):
        self.assertEqual(self.save("1 row failed", slot_done=True), ("mcg_push_v1", "2026-12-16T00", "1 row failed"))


class PushPendingTest(unittest.TestCase):
    """The summary line the Node runner parses (parseRunnerSummary) must stay."""

    NODE_SUMMARY = re.compile(r"Pushed to mcg_clocking_tbl:\s*(\d+)\s+rows,\s*skipped:\s*(\d+)", re.I)

    def run_push(self, orange, rows):
        db_rows = [{
            'ID': r['ID'], 'StaffNo': r['StaffNo'], 'TrDateTime': r['Transaction Date Time'],
            'TrDate': r['Transaction Date'], 'TrController': r['TrController'],
            'ClockEvent': r['ClockEvent'], 'UnitNo': r['UnitNo'],
        } for r in rows]
        employee = FakeEmployee(orange, rows, pending_rows=db_rows)
        out = io.StringIO()
        with mock.patch.object(att, "connect_data_employee", return_value=employee), \
                mock.patch.object(att, "connect_orange_temp", return_value=orange), \
                mock.patch.object(att, "ensure_tbl_attendance_report_pushed_at"), \
                mock.patch.object(att, "sleep"), \
                contextlib.redirect_stdout(out):
            try:
                return att.push_pending_to_mcg_clocking_tbl({}, 500), out.getvalue(), employee
            except att.MCGPushError as e:
                return e, out.getvalue(), employee

    def test_success_returns_counts_and_prints_the_summary(self):
        rows = make_rows(5)
        (pushed, skipped, total, pushed_rows), out, employee = self.run_push(FakeOrange(), rows)

        self.assertEqual((pushed, skipped, total), (5, 0, 5))
        self.assertEqual(pushed_rows, rows)
        self.assertEqual(self.NODE_SUMMARY.search(out).groups(), ("5", "0"))
        self.assertTrue(employee.closed)

    def test_failure_still_prints_the_summary(self):
        rows = make_rows(5)
        orange = FakeOrange()
        orange.insert_actions[rows[3]['StaffNo']] = [truncation()]
        error, out, _employee = self.run_push(orange, rows)

        self.assertIsInstance(error, att.MCGPushError)
        self.assertEqual(self.NODE_SUMMARY.search(out).groups(), ("4", "1"))
        self.assertIn("failed=1, not_attempted=0", out)


class Run10MinTest(unittest.TestCase):
    """--run-10min saves the ingest watermark even when the push fails, then exits 2."""

    SLOT = "2026-12-16T00"

    def run_main(self, push):
        state_saves = []
        push_state_saves = []
        argv = ["attendance_report_modv8_1.py", "--run-10min", "--job-name", "attendance_ingest_v1", "--push-limit", "50"]
        conn = mock.Mock()
        empty_scans = pd.DataFrame({'TrDateTime': [], 'TrDate': [], 'CardNo': []})
        empty_processed = pd.DataFrame({'TrDateTime': [], 'TrDate': [], 'dtTransaction': [], 'ClockEvent': []})
        previous = {'LastProcessedTrDateTime': datetime(2026, 12, 15, 7, 0, 0), 'LastProcessedCardNo': '123'}
        out, err = io.StringIO(), io.StringIO()
        patches = [
            mock.patch.object(sys, "argv", argv),
            mock.patch.dict(os.environ, {"ATTENDANCE_WAID": ""}),
            mock.patch.object(att, "connect_data_employee", return_value=conn),
            mock.patch.object(att, "connect_data_db", return_value=conn),
            mock.patch.object(att, "ensure_attendance_job_state_table"),
            mock.patch.object(att, "load_attendance_job_state", return_value=previous),
            mock.patch.object(att, "retrieve_attendance_transactions", return_value=empty_scans),
            mock.patch.object(att, "apply_clock_event_logic", return_value=empty_processed),
            mock.patch.object(att, "insert_data", return_value=(0, 0, 0, 0, None, None)),
            mock.patch.object(att, "should_auto_push_now", return_value=(True, self.SLOT)),
            mock.patch.object(att, "push_pending_to_mcg_clocking_tbl", side_effect=push),
            mock.patch.object(att, "send_whatsapp_push_report"),
            mock.patch.object(att, "save_auto_push_state", side_effect=lambda *a, **k: push_state_saves.append((a, k))),
            mock.patch.object(att, "save_attendance_job_state", side_effect=lambda *a: state_saves.append(a)),
        ]
        exit_code = None
        with contextlib.ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)
            stack.enter_context(contextlib.redirect_stdout(out))
            stack.enter_context(contextlib.redirect_stderr(err))
            try:
                att.main()
            except SystemExit as e:
                exit_code = e.code
        return exit_code, state_saves, push_state_saves, err.getvalue()

    def assert_watermark_saved(self, state_saves):
        self.assertEqual(len(state_saves), 1)
        _conn, job, last_dt, _card, _run_at, last_error = state_saves[0]
        self.assertEqual((job, last_dt, last_error), ("attendance_ingest_v1", datetime(2026, 12, 15, 7, 0, 0), None))

    def push_error(self, stop_reason=None, failed=False):
        result = att.MCGPushResult(total=50, chunk_rows=100)
        result.pushed_rows = make_rows(10)
        result.stop_reason = stop_reason
        if failed:
            result.failed = [(make_rows(1)[0], "error 2628: truncated")]
        return att.MCGPushError(result)

    def test_aborted_push_keeps_the_slot_and_fails_the_run(self):
        def push(*_a, **_k):
            raise self.push_error(stop_reason="the Orange transaction for rows 11-20 was lost (error 1205: ...)")

        exit_code, state_saves, push_state_saves, err = self.run_main(push)

        self.assertEqual(exit_code, att.PUSH_FAILED_EXIT_CODE)
        self.assert_watermark_saved(state_saves)
        (args, kwargs), = push_state_saves
        self.assertEqual(args[1], self.SLOT)
        self.assertIn("Stopped after pushing 10 of 50 rows", args[2])
        self.assertEqual(kwargs, {"slot_done": False})
        self.assertTrue(err.strip().splitlines()[-1].startswith("Orange push failed: Stopped after pushing 10 of 50"))

    def test_rows_left_pending_close_the_slot_and_fail_the_run(self):
        def push(*_a, **_k):
            raise self.push_error(failed=True)

        exit_code, state_saves, push_state_saves, _err = self.run_main(push)

        self.assertEqual(exit_code, att.PUSH_FAILED_EXIT_CODE)
        self.assert_watermark_saved(state_saves)
        (args, kwargs), = push_state_saves
        self.assertEqual(kwargs, {"slot_done": True})

    def test_unreachable_orange_keeps_the_slot_and_fails_the_run(self):
        def push(*_a, **_k):
            raise SqlError(20009, b"DB-Lib error message 20009, severity 9:\nUnable to connect: Adaptive Server is unavailable\n")

        exit_code, state_saves, push_state_saves, err = self.run_main(push)

        self.assertEqual(exit_code, att.PUSH_FAILED_EXIT_CODE)
        self.assert_watermark_saved(state_saves)
        (args, kwargs), = push_state_saves
        self.assertEqual(args[1:], (self.SLOT, "error 20009: Unable to connect: Adaptive Server is unavailable"))
        self.assertEqual(kwargs, {})
        self.assertIn("Orange push failed: error 20009", err)

    def test_successful_push_moves_the_slot_and_exits_normally(self):
        exit_code, state_saves, push_state_saves, _err = self.run_main(lambda *_a, **_k: (5, 0, 5, make_rows(5)))

        self.assertIsNone(exit_code)
        self.assert_watermark_saved(state_saves)
        (args, kwargs), = push_state_saves
        self.assertEqual(args[1:], (self.SLOT, None))


if __name__ == "__main__":
    unittest.main()
