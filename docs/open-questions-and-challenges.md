# Open Questions and Challenges

- The repository's legacy API routes are not yet fully catalogued in `docs/openapi.yaml`; the new operations contract is documented completely.
- Running jobs are persisted, but an interrupted process does not automatically resume a partially completed job after container restart.
- `replace: true` uses the existing attendance script's replacement semantics. It replaces matching event identities and removes matching `No Shift Data` rows, but it is not a wholesale delete of the employee/date range.
- The configured CIDR assumes the operator workstation reaches the backend from `10.60.10.0/24`; deployments behind a reverse proxy must define trusted proxy behavior before relying on forwarded client IPs.
- Docker does not restart a container that is running but unhealthy. Since 2026-12-15 the backend exits when it crashes, so `restart: unless-stopped` covers crashes, but an API process that hangs without exiting still needs a manual `docker compose restart backend` or an autoheal sidecar.
- Express 4 does not catch a rejected async route handler, and some routes still have no error handling, for example `PUT /api/attendance/runner/config` and `PUT /api/sync/config`. A database error there now costs a container restart instead of an indefinite outage.
- In the production container Python's clock is UTC, while `TrDateTime` holds WITA wall-clock time. `--run-10min` therefore ends its window at `datetime.now()`, 8 hours behind, and scans are ingested about 8 hours late.
- The Orange push checks `mcg_clocking_tbl` before each insert, with no lock in the script. Two runners pushing at the same time could insert duplicate rows unless Orange enforces uniqueness. A local `npm run dev:full` with the production `.env` is such a second runner, so only one runner should be enabled at a time.

