# Architecture

The scanner is a modular monolith. Its hard boundary is **asset inventory**, not vulnerability assessment.

`Asset -> ScanService -> Connection -> Collectors -> RawInventory -> Normalizer -> InventoryService/DB -> Diff/History -> API/Export/UI`

Connections and collectors are interfaces. Collectors return domain data and do not access PostgreSQL. The scan service owns orchestration, status, timeout and persistence. Scheduler calls the same scan engine as manual scans.

No CVE, NVD, CPE, CVSS, KEV, Telegram or vulnerability matching code is part of this product.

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
