# Functional Specification

## Operations API

An authorized operator can:

1. Compare one employee's Orange/RANHR schedule with `OrangeScheduleDaily` for up to 31 days.
2. Backfill schedules for selected employees or all Orange employees for up to 120 days.
3. Rebuild attendance from DataDBEnt for one employee or all MTI employees for up to 31 days.
4. Preview attendance rows eligible for forwarding.
5. Forward pending rows or idempotently replay previously processed rows to Orange/RANHR.
6. Poll asynchronous mutation jobs by ID.

All operations require an API key and an allowed source IP. All-user, replace, and replay mutations require `confirm: true`.


## Attendance controller eligibility

The default attendance ingest controller allowlist includes `Halte SS - Makarti`. `TR_CONTROLLER_LIST`, when supplied, overrides the default list. This filter applies when reading source scans; historical scans require a bounded backfill if already passed by the incremental watermark.

## Orange push

Pending Clock In/Out rows reach Orange/RANHR at the 00:00 and 12:00 WITA push slots, or on demand through push-now and the operations push. A row that cannot be pushed stays pending for a later push, and no row is marked as pushed unless Orange has it. When a scheduled push stops early, the next 10-minute run tries the slot again.

The WhatsApp push report lists the rows that reached Orange. Its last line is `Completed`, or a warning when the push stopped early or left failed rows pending. A push that does not get every row through is recorded as a failed attendance run, with the reason, in the runner status and `AttendanceRunnerLogs`.
