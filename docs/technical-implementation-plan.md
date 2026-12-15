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

