# Architecture

Kage Inventory is a modular monolith for credentialed asset inventory. The FastAPI backend orchestrates collection and persists results in PostgreSQL. The React interface reads the same API as integrations.

```mermaid
flowchart LR
    Task["Task or schedule"] --> Queue["PostgreSQL scan queue"]
    Queue --> Worker["Inventory worker"]
    Worker --> Collector["SSH or WinRM collectors"]
    Collector --> Snapshot["Normalized snapshot"]
    Snapshot --> Registry["Software registry and changes"]
    Snapshot --> Json["CVE Monitor JSON"]
    Registry --> Reports["Software reports"]
```

Collectors return domain data to the scan service. The scan service handles orchestration, timeouts, status, and persistence. Scheduled and manual runs share the same engine. CVE Monitor consumes exported inventory for vulnerability assessment.

## Scan jobs

The `scans` table is the queue for both manual and scheduled scans. PostgreSQL
enforces one `QUEUED` or `RUNNING` scan per asset. In-process workers claim rows
using `FOR UPDATE SKIP LOCKED` and hold a PostgreSQL advisory lock per asset
through transport cleanup and the result commit. Each API process starts
`MAX_CONCURRENT_SCANS` workers with a separate connection pool for those locks.

A queued cancellation is immediate. A running cancellation is persisted and
the API returns the current `RUNNING` state until the worker drains and cleans
up the transport. The same cleanup applies to timeouts. Synchronous WinRM
calls can outlast the scan deadline. The worker retains ownership while
waiting for them. Successful completion
continues to use the API's existing `SUCCESS` and `PARTIAL_SUCCESS` statuses.

Recovery runs at startup and periodically. A `RUNNING` job whose asset lock
has been released is requeued with the same scan ID, or marked `CANCELLED` if
cancellation was requested. Recovery can repeat collection after a hard stop.
Stop the old scanner processes before applying the queue migration and starting
the new version, since older versions do not take the PostgreSQL asset lock.

Run the PostgreSQL integration suite from `backend` with
`TEST_DATABASE_URL=postgresql+asyncpg://user:password@host/database python -m pytest`.
Use a test database with permission to create schemas. The tests apply the
Alembic migrations in isolated schemas.

## CVE-Monitor

Operators download a validated [inventory JSON file](cve-monitor-integration.md)
and import it manually. The [import brief](cve-monitor-tz.md) describes the
consumer changes. Previous feed data remains stored for upgrades. The application
has no feed endpoints and no feed writers.

## Collection profiles and verification

Scan tasks expand configured addresses and collect through the selected credentials. Connection checks open the target transport, authenticate, run a fixed read-only identity command, and parse the result. The scan task view supports checks for selected targets. Discovery records authenticated host identities. Software and full inventory profiles produce snapshots.

Use a network segment to keep overlapping address spaces distinct. Updating an existing asset address preserves the asset ID and records the previous address. Both asset histories are available after a review.

Windows targets accept configured local executable files or directories for portable software. The asset overview lists the roots actually checked, file counts and scope errors when present in the snapshot. Installer dates and sizes only appear when the original metadata supplies them. The timestamp in Last seen records collection.

## Segment workers and data exchange

The controller accepts remote inventory workers over HTTPS. Set `REMOTE_WORKER_TOKENS` to a JSON object mapping segment names to strong worker tokens. These segments are claimed by their configured workers. `SEGMENT_SCAN_LIMITS` maps segment names to maximum concurrent inventory jobs. Task-level limits and weekly schedules are available in the scan task editor.

Run the backend image with `python -m app.segment_worker` on a machine in the segment. Supply `KAGE_CONTROLLER_URL`, `KAGE_WORKER_SEGMENT`, `KAGE_WORKER_ID`, and `KAGE_WORKER_TOKEN` in that worker's environment. Use the controller's trusted HTTPS endpoint. Credentials sent to the worker are only the credentials selected for the claimed job. A lost worker lease appears as a failed scan.


Set `CVE_MONITOR_IMPORT_URL` to the full inventory import endpoint, for example `https://monitor.example/api/v1/inventory/imports`. If required by the endpoint, set `CVE_MONITOR_TOKEN`. New snapshots are queued for delivery. Retries reuse the snapshot's export identifier and contents. Manual JSON export remains available.
