# Technical Implementation Plan

## Operations gateway

`backend/routes/operations.ts` is mounted at `/api/operations`. It reuses typed schedule functions and invokes the existing attendance Python processor with validated arguments. It never accepts executable paths or commands from requests.

Mutations run asynchronously, one at a time. State is recorded in `dbo.OperationsJobs`; current-process jobs also expose live progress from memory.

Authentication uses `X-Operations-Key` with constant-time comparison. Network access is restricted using `OPERATIONS_ALLOWED_IPS`, supporting individual IPv4 addresses and IPv4 CIDR rules.

Attendance replay is idempotent at the Orange target through the existing `(finger_print_id, date_time, function_key)` lookup.

## In-process schedulers

The API process runs three loops: the MTIUsers sync (`backend/routes/sync.ts`), the OrangeScheduleDaily prefetch (`backend/routes/scheduling.ts`), and the attendance runner (`backend/routes/attendance.ts`). Every timer tick runs through `runThenReschedule` (`backend/utils/scheduler.ts`), which logs a failed run and always arms the next one. Writing a run's log row is best effort, because the failure path writes it exactly when the database is likely down.

Node exits on an unhandled rejection, and neither timers nor Express 4 route handlers catch one, so the run functions must not reject. `backend/routes/schedulers.test.ts` takes the database down mid-loop to check this for each loop.

The production container runs the API without watch mode (`npm run server`). If the process still dies, the container exits and the compose restart policy starts it again.

## Orange push

`backend/attendance_report_modv8_1.py` copies Clock In/Out rows of `tblAttendanceReport` (EmployeeWorkflow) to ORANGE `mcg_clocking_tbl` and marks them `Processed = 1`, `PushedAt = GETDATE()`. The scheduled run (`--run-10min`) pushes once per slot: 00:00 and 12:00 WITA (`MCG_PUSH_HOURS`), tracked in `AttendanceJobState` as `mcg_push_v1`. `POST /api/attendance/push-now` (`--push-now-report`) and `POST /api/operations/attendance/push` (`--push-mcg`) push on demand. All of them go through `_push_rows_to_mcg`.

The two databases share no transaction, so the push works in chunks of `ATTENDANCE_PUSH_CHUNK_ROWS` rows (default 100, at most 1000). For each chunk it inserts the rows Orange does not have yet, matched on `finger_print_id`, `date_time`, and `function_key`. Then it commits Orange, marks exactly those rows by `ID`, and commits EmployeeWorkflow. A row is never marked before its Orange row is committed. A failure between the two commits leaves Orange rows unmarked; the next push finds them and only marks them.

pymssql opens a transaction when it connects and after each commit or rollback, and it does not notice when SQL Server rolls one back by itself, as it does for a deadlock victim. Later statements would then commit one by one, and the final COMMIT fails with error 3902. So after any error the push checks `@@TRANCOUNT` and `XACT_STATE()` on its Orange connection:

- The transaction is gone: the push rolls back the chunk. A chunk lost to a deadlock (error 1205) runs again, up to two times; anything else stops the push.
- The transaction is still open, so only the row's own statement failed (for example a value too long for a column): that row stays pending and the push goes on.

A failed Orange commit, or a failed marking, also stops the push. Rows pushed before a stop stay pushed.

When a push does not get every row through, the script exits with code 2, with `Orange push failed: <reason>` as its last stderr line; other unexpected errors in `--push-now-report` and `--push-mcg` still end in a Python traceback (exit code 1). The Node runner records any non-zero exit as a failed run, and `describeFailedExit` (`backend/utils/processExit.ts`) adds that last stderr line to the run's `error`. `--run-10min` saves the ingest watermark before it exits, so a failed push never holds back ingest.

| Push outcome | `mcg_push_v1` slot | `LastError` | WhatsApp push report |
|---|---|---|---|
| Every row pushed | new slot | NULL | ends `Completed` |
| Some rows failed, the rest pushed | new slot | first failed row | ends with a warning |
| Stopped early | previous slot, so the next 10-minute run tries again | reason | ends with a warning, if any row was pushed |
| Orange or EmployeeWorkflow unreachable | previous slot | reason | none |

`backend/tests/test_mcg_push.py` covers these paths with fake connections that behave like pymssql. Run it with `python -B -m unittest discover -s backend/tests -v`; it needs `pymssql` and `pandas` installed but no database.

