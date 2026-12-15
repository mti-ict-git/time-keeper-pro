# Implementation Roadmap

## Phase: Authenticated Operations Gateway

Status: complete

### Objective

Allow local administrators to execute bounded schedule recovery and attendance recovery through the production backend network boundary.

### Source documents

- `docs/functional-specification.md`
- `docs/technical-implementation-plan.md`
- `docs/database-schema-specification.md`
- `docs/openapi.yaml`
- `docs/open-questions-and-challenges.md`

### Checklist

- [x] API-key and IP-allowlist middleware
- [x] Persistent asynchronous job records
- [x] Schedule compare and selected/all-user backfill
- [x] Attendance selected/all-user backfill
- [x] Attendance preview and filtered idempotent replay
- [x] Explicit confirmation for broad/destructive modes
- [x] OpenAPI and operator examples

### Challenge / verification

- `npx tsc --noEmit`: passed.
- Python AST syntax check: passed.
- Attendance CLI help exposes all new bounded replay arguments.
- `npm run lint`: zero errors; seven pre-existing Fast Refresh warnings.
- `git diff --check`: passed.
- No production backfill or replay was executed during implementation.


## Maintenance: Halte SS - Makarti controller (2026-10-26)

Status: complete

- Objective: include scans from `Halte SS - Makarti` in default attendance ingest.
- Sources: `docs/functional-specification.md`, `backend/attendance_report_modv8_1.py`.
- [x] Extend the default controller list and document environment override behavior.
- Output: updated default ingest allowlist.
- Verification: Python AST parse passed; diff reviewed for a single controller addition. No live ingest, push, or backfill executed.
- OpenAPI reviewed: no route, payload, or API contract changes required.

## Maintenance: Backend self-recovery after scheduler failures (2026-12-15)

Status: complete

- Objective: a database outage during a scheduled run must not take the API down, and a crashed API must come back without manual action. On 2026-12-09 around 19:05 WITA an attendance run was never logged, the API process died, and `tsx watch` kept the container "Up (unhealthy)" with nothing listening on :5000 until a manual restart on 2026-12-15. Ingest and the Orange push stopped for those six days.
- Sources: `docs/technical-implementation-plan.md`, `docs/wiki/running.md`, `backend/routes/attendance.ts`, `backend/routes/sync.ts`, `backend/routes/scheduling.ts`, `docker-compose.yml`, `Dockerfile.backend`.
- [x] Attendance runner, MTIUsers sync, and OrangeScheduleDaily prefetch: every timer tick runs through `runThenReschedule` (`backend/utils/scheduler.ts`), which logs a failed run and always arms the next one. The prefetch startup sweep catches its own failure.
- [x] Run-log writes are best effort in the three loops and in the runner's dry-run/push-now and the prefetch backfill routes. A failed write is logged (`run_log_save_failed` for the runner) instead of thrown, and `runAttendanceNow` logs anything else it hits as `run_error`.
- [x] A sync whose log write fails is no longer counted as a failed sync, so it does not trigger the retry backoff.
- [x] The production backend runs `npm run server` (no watch) in `Dockerfile.backend` and `docker-compose.yml`, so a process exit stops the container and `restart: unless-stopped` starts it again.
- Output: `backend/utils/scheduler.ts`; scheduler changes in the three route modules; `backend/routes/schedulers.test.ts` with a Node `backend` project in `vitest.config.ts`; backend command in compose and the Dockerfile.
- Verification:
  - `backend/routes/schedulers.test.ts` takes the database down in the middle of each loop. Against the previous code all three tests failed: each loop raised an unhandled rejection carrying the simulated outage error and armed no next run. With the change all three pass; `npm test` passes 4/4, including the existing frontend test.
  - Plain `tsx` exited with code 1 when a timer callback rejected. `tsx watch` printed the same error and was still running 10 s later, which matches the production symptom.
  - `docker compose config` is valid and resolves `backend.command` to `npm run server`.
  - `npx tsc -p tsconfig.node.json` adds no errors. Its three errors (`requestTimeout` in the contractor route, `backend/scripts/debug_attendance_case.ts`) are identical on HEAD. `npx tsc -p tsconfig.app.json --noEmit` passed. ESLint on the changed files is clean.
  - This change ran no production ingest, push, or backfill.
- OpenAPI reviewed: no change required. No route, payload, or status code was added or changed, and the runner, sync, and prefetch routes are not catalogued in `docs/openapi.yaml`.
- Deploy: `git pull`, then `docker compose up -d backend`. This recreates the container with the new command, with no image rebuild. After later code updates, run `docker compose restart backend`, because the code no longer hot-reloads.
- Deployed to production on 2026-12-15 at 14:10 WITA. The outage backlog (7,227 Clock In/Out rows from 2026-12-09 to 2026-12-15) reached Orange by 16:10 and was verified row by row; see `docs/journal.md`.

## Maintenance: Orange push error handling (2026-12-15)

Status: complete

- Objective: a failed Orange push must stop cleanly, leave every row it could not push pending, and show up as a failed run. During the 2026-12-15 catch-up a deadlock (error 1205) rolled back the push's Orange transaction about 18 minutes in. The push did not notice: it inserted 2,650 more rows outside any transaction, lost every `Processed` mark when its final commit failed (error 3902), and the runner still reported success.
- Sources: `docs/open-questions-and-challenges.md`, `docs/technical-implementation-plan.md`, `docs/database-schema-specification.md`, `docs/functional-specification.md`, `docs/openapi.yaml`, `backend/attendance_report_modv8_1.py`, `backend/routes/attendance.ts`, `backend/routes/operations.ts`.
- [x] The push works in chunks of `ATTENDANCE_PUSH_CHUNK_ROWS` rows (default 100, at most 1000). It commits each chunk in Orange first, then marks exactly those rows `Processed = 1` with one `UPDATE ... WHERE ID IN (...)` and commits that.
- [x] After any error the push asks SQL Server whether its Orange transaction is still open (`@@TRANCOUNT`, `XACT_STATE()`). A lost transaction stops the push, except that a chunk lost to a deadlock first runs again, up to two times. A row whose own statement fails, while the transaction survives, is left pending and the push goes on.
- [x] A failed Orange commit or failed marking stops the push. Rows that reached Orange without their mark are marked by the next push, which does not insert them again.
- [x] `--run-10min` still saves the ingest watermark when its push fails, then exits with code 2, with `Orange push failed: <reason>` as its last stderr line. A push that stopped early keeps the previous `mcg_push_v1` slot, so the next 10-minute run tries again. A push that only left failed rows behind closes the slot and keeps the error in `LastError`. `--push-now-report` and `--push-mcg` exit with code 2 the same way.
- [x] The runner's `error` in `/api/attendance/runner/status`, `AttendanceRunnerLogs`, and the `run_end` log line now ends with the script's last stderr line, after `Exited with code N`.
- [x] When a push fails part way, the WhatsApp push report lists the rows that did reach Orange and ends with a warning line instead of `Completed`. A failed push that pushed nothing sends no report. A report that cannot be built or sent is logged and no longer counts as a failed push.
- [x] The legacy `--insert-mcg` path uses the same chunked push. `insert_data_to_mcg_clocking_tbl` is removed.
- Output: `backend/attendance_report_modv8_1.py`; `backend/tests/test_mcg_push.py`; `backend/utils/processExit.ts` and `backend/utils/processExit.test.ts`; one line in `backend/routes/attendance.ts`.
- Verification:
  - `python -B -m unittest discover -s backend/tests -v`: 20 tests pass. The fake connections follow pymssql: a connection starts inside a transaction, and after SQL Server rolls that transaction back, statements commit one by one until COMMIT fails with 3902. The tests cover chunked commits with marks written only for rows Orange has committed (the fake raises otherwise), rows already in Orange, a deadlock that clears on retry, a lasting deadlock, a failing row, a lost connection, a failed Orange commit, failed marking repaired by the next push without duplicates, the slot rules, the summary line the Node runner parses, and `--run-10min` saving the watermark and exiting 2 on each kind of failure.
  - Challenge: the same fakes drove the push from `HEAD` before this change through a deadlock that lasts three attempts. It inserted 14 of 30 rows outside a transaction, failed its commit with 3902, and marked nothing, as on 2026-12-15. The new push stopped with no row inserted outside a transaction.
  - pymssql against SQL Server, on EmployeeWorkflow with a session temp table only: right after connect `@@TRANCOUNT, XACT_STATE()` is `(1, 1)`; after a statement error (2628) it is still `(1, 1)`; after a transaction-aborting error it is `(0, 0)`; COMMIT then fails with `Cannot commit transaction: (3902, ...)`, the 2026-12-15 error; `rollback()` restores `(1, 1)`.
  - `npx vitest run`: 8/8 pass, including 4 new `describeFailedExit` tests. `npx tsc -p tsconfig.node.json --noEmit` shows only its three existing errors (`requestTimeout` twice in `backend/routes/attendance.ts`, `backend/scripts/debug_attendance_case.ts`). ESLint on the changed TypeScript files is clean.
  - Production runs Python 3.9 (`node:20-bullseye-slim`). Both Python files parse with the 3.9 grammar; only Python 3.12 is installed here, so the tests did not run on 3.9.
  - `--push-now-report --dry-run --push-limit 5` with the production `.env` found 0 pending rows and changed nothing: `mcg_push_v1` stayed `2026-12-15T12` with no error. No push to Orange ran during this change.
- OpenAPI reviewed: `POST /api/operations/attendance/push` now says that its job ends `failed` when any row is not pushed, which can now happen where the old push reported success; version 1.0.1. No route, payload, or status code changed. The runner and push-now routes are not catalogued in `docs/openapi.yaml`.
- Deploy: `git pull`, then `docker compose restart backend` for the Node change. Each run starts the Python script anew, so the push change applies from the first run after `git pull`. Avoid the minutes around 00:00 and 12:00 WITA, when the scheduled push runs.
