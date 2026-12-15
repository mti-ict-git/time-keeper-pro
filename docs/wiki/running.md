# Running & Operations

## Prerequisites

- Node.js (Dockerfiles use Node 20; local dev should be compatible).
- Access to the required MSSQL instances (Main DB, and optionally Orange/DataDB).
- Optional: LDAP server connectivity for AD auth and user import.

## Install

From the repository root:

```bash
npm install
```

## Environment Variables

### Backend

Minimum required for most API endpoints:

- `DB_SERVER`
- `DB_USER`
- `DB_PASSWORD`
- `DB_NAME`
- `DB_PORT` (optional, default 1433)
- `PORT` (optional, default 5000)

Optional features:

- Schedule sync from Orange DB: `ORANGE_DB_*` + `ORANGE_SCHEMA`/`ORANGE_EMPLOYEE_TABLE`/`ORANGE_DAY_TYPE_PROC` (see [database.md](./database.md))
- Sync scheduler tuning:
  - `SYNC_INTERVAL_MINUTES` (default 5)
  - `SYNC_RETRY_BASE_MS` (default 30000)
  - `SYNC_RETRY_MAX_MS` (default 300000)
- Attendance status thresholds:
  - `STATUS_EARLY_MINUTES`, `STATUS_ONTIME_MINUTES`, `STATUS_LATE_MINUTES`
- Controller list filtering:
  - `CONTROLLER_INCLUDE`, `CONTROLLER_EXCLUDE`
- LDAP auth:
  - `LDAP_URL`, `LDAP_BASE_DN`, `LDAP_BIND_DN`, `LDAP_BIND_PASSWORD`

### Frontend (Vite)

- `VITE_API_BASE_URL` (default `/api`)
- `VITE_USE_RELATIVE_API_URL` (default `true`)
- `VITE_BACKEND_URL` (when `VITE_USE_RELATIVE_API_URL=false`, build absolute API URLs)
- `VITE_SUPERADMIN_USER`, `VITE_SUPERADMIN_PASS` (client-side “superadmin” fallback for admin UI)

## Run (Local, Recommended for Development)

Run frontend and backend together:

```bash
npm run dev:full
```

Or run separately:

```bash
npm run server:dev
npm run dev
```

Expected ports:

- Frontend: `http://localhost:9000` (see [vite.config.ts](file:///c:/Scripts/Projects/time-keeper-pro/vite.config.ts))
- Backend: `http://localhost:5000` (default `PORT`)

Health checks:

- `GET http://localhost:5000/api/health`
- `GET http://localhost:5000/api/health/db`

## Run (Docker)

1. Create a `.env` file at the repo root with your backend env vars (at least `DB_*`; add `ORANGE_DB_*` if using sync).
2. Start:

```bash
docker compose up --build
```

Notes:

- The `web` container uses `VITE_BACKEND_URL=http://backend:5000` (see [docker-compose.yml](file:///c:/Scripts/Projects/time-keeper-pro/docker-compose.yml#L27-L44)).
- The MSSQL server is not provisioned by Compose and must be reachable from the containers.
- The backend container runs `npm run server`, without watch mode. If the API process dies, the container exits and `restart: unless-stopped` starts it again. The code is bind-mounted, so after a `git pull` run `docker compose restart backend` to load it.
- `npm run dev:full` uses the same `.env`. With the production databases and `ATTENDANCE_ENABLED=true`, a workstation runs the real ingest and Orange push next to production. Disable the runner locally unless you intend that.

## Database Schema Setup

Apply the repo’s schema scripts to the Main DB:

```bash
npm run db:apply-schema
```

This applies SQL files under [backend/schema](file:///c:/Scripts/Projects/time-keeper-pro/backend/schema).

## Tests

```bash
npm test
```

Watch mode:

```bash
npm run test:watch
```

Python tests for the attendance script's Orange push (standard library `unittest`; they need `pymssql` and `pandas` installed but no database):

```bash
python -B -m unittest discover -s backend/tests -v
```

`-B` keeps Python from rewriting the `.pyc` files that are tracked under `backend/__pycache__`.

## Troubleshooting

- Vite proxy backend port mismatch:
  - If the frontend is proxying `/api` to a different port than your backend, set `VITE_BACKEND_URL=http://localhost:5000` or adjust the Vite proxy target in [vite.config.ts](file:///c:/Scripts/Projects/time-keeper-pro/vite.config.ts).
- Missing tables:
  - Some endpoints return empty results when optional tables are absent (e.g., `ScheduleChangeLog`, `AttendanceScheduleLock`).
  - `tblAttendanceReport`, `MTIUsers`, and `Users` are expected to exist already; ensure they are present in the Main DB.
- Backend container shows `Up ... (unhealthy)` and port 5000 refuses connections:
  - The API process is not running. Save its log first (`docker logs -t --tail 200 timekeeper-backend > backend.log 2>&1`), then run `docker compose restart backend`.
  - The API takes a while to start listening, about 20 s on a workstation. A `curl -s` sent straight after the restart prints nothing; use `curl -sS` to see the connection error, and retry.
- An attendance run shows `success: false` with `Exited with code 2: Orange push failed: ...`:
  - The Orange push did not get every row through. Rows it pushed are in Orange and marked; the others are still pending (`Processed = 0`) and nothing needs to be undone.
  - `Stopped after pushing ...` means the push stopped early, for example on a lost connection or a deadlock that persisted. The `mcg_push_v1` slot in `AttendanceJobState` stays on the previous slot, so the next 10-minute run tries again by itself.
  - `... rows failed and stay pending; first: ID ...` means each of those rows failed on its own, usually on a value Orange rejects. The slot is closed; fix the named row in `tblAttendanceReport`, and the next push sends it.
- The UI shows `Failed to fetch …: 500` with no other message:
  - The Vite proxy could not reach the backend, because it is down or still starting. Errors from the backend itself always include a message.

