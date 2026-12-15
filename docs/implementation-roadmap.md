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
