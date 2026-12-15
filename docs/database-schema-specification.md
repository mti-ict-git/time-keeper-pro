# Database Schema Specification

## OperationsJobs

Created automatically in `EmployeeWorkflow.dbo` when the first operations mutation is queued.

| Column | Type | Purpose |
|---|---|---|
| id | uniqueidentifier | Job identifier and primary key |
| type | nvarchar(80) | Operation type |
| status | nvarchar(20) | queued, running, succeeded, or failed |
| paramsJson | nvarchar(max) | Validated request parameters |
| progressJson | nvarchar(max) | Latest progress snapshot |
| resultJson | nvarchar(max) | Completion result |
| error | nvarchar(max) | Failure detail |
| createdAt | datetime2 | Queue time |
| startedAt | datetime2 nullable | Start time |
| finishedAt | datetime2 nullable | Completion time |

Existing tables used by the operations API: `OrangeScheduleDaily`, `tblAttendanceReport`, and the Orange `mcg_clocking_tbl` target.

## Orange push state

- `tblAttendanceReport.Processed` and `PushedAt`: ingest inserts Clock In/Out rows with `Processed = 0` and other events with `Processed = 1`. The push sets `Processed = 1` and `PushedAt = GETDATE()` only after the row's chunk is committed in Orange `mcg_clocking_tbl`.
- `AttendanceJobState`, row `JobName = 'mcg_push_v1'`: `LastProcessedCardNo` holds the last finished push slot (`YYYY-MM-DDTHH`, WITA) and `LastError` the last push error, NULL after a clean push. A push that stopped early keeps the previous slot. A push that went through every row but left some failed rows pending records the new slot and keeps the error.

