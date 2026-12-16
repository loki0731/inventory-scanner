# Logging and audit

Kage Inventory has three independent journals. Their access and retention settings differ.

| Journal | Storage | Access |
| --- | --- | --- |
| Technical Logs | JSON lines on backend stdout, collected and rotated by Docker | Operators with access to the Docker host. Kage does not serve these logs through its API. |
| Audit Log | PostgreSQL, `audit_events` | `audit:read`. Report Builder additionally requires `inventory:read` and `exports:read`. |
| Scan Diagnostics | Stage events on scan records and task target results | `scans:read`, including existing TXT downloads. Task cancellation requires `scans:manage`. |

Permissions are workspace-wide in the current Kage model. Project and segment assignments do not grant or restrict access separately. Report jobs recheck audit access when they start. Browsing, reopening and downloading an audit report also check audit access.

## Technical events

Each HTTP request receives a server-generated `request_id`. The client can read it from `X-Request-ID`. Logs use the route template, method, status and elapsed time. Successful health probes, empty worker claims and successful heartbeats are excluded. Application code does not capture HTTP bodies or request headers as log fields.

The formatter accepts a limited set of context fields. Exception stacks include frame file names, function names and line numbers. Exception messages, source code and local variables are excluded from stack traces. Transport, SQL and collector exceptions use fixed messages and codes. Audit metadata selects explicitly permitted fields and removes sensitive keys recursively. TXT contains diagnostic stages and reason codes. Legacy error strings are not used as the new failure reason shown in TXT.

Example technical event:

```json
{"timestamp":"2026-12-16T14:00:00+00:00","level":"WARNING","event_code":"WINRM_AUTH_FAILED","message":"Credentialed inventory phase failed","service":"kage-inventory","component":"services","logger":"app.services.scan_service","correlation_id":"760a11f811f94d80824ecd53bb6be6f59","task_id":17,"scan_id":391,"asset_id":92,"attempt":1,"status":"AUTH_FAILED","exception_type":"AuthenticationError","stack_trace":[{"file":"scan_service.py","line":320,"function":"collect_with_credential"}]}
```

| Area | Technical event codes |
| --- | --- |
| HTTP | `API_REQUEST_COMPLETED`, `API_REQUEST_FAILED` |
| Scan | `SCAN_QUEUED`, `SCAN_STARTED`, `REMOTE_SCAN_STARTED`, `SCAN_COMPLETED`, `SCAN_FAILED`, `SCAN_COLLECTION_FAILED` |
| Transport and collection | `SSH_CONNECTION_FAILED`, `WINRM_AUTH_FAILED`, `WINRM_TRANSPORT_CONFIGURED`, `WINRM_CONNECTED`, `WINRM_COMMAND_STARTED`, `WINRM_COMMAND_TIMEOUT`, `COLLECTOR_FAILED`, `INVENTORY_COLLECTION_COMPLETED`, `SOFTWARE_NORMALIZATION_FAILED` |
| Database and scheduling | `DATABASE_OPERATION_FAILED`, `SCHEDULER_SCAN_FAILED`, `SCHEDULER_TASK_SKIPPED`, `SCHEDULER_TASK_FAILED` |
| Export | `REPORT_GENERATION_STARTED`, `REPORT_GENERATION_COMPLETED`, `REPORT_GENERATION_FAILED`, `INVENTORY_EXPORT_COMPLETED`, `INVENTORY_EXPORT_FAILED` |
| Integration | `CVE_DELIVERY_COMPLETED`, `CVE_DELIVERY_RETRY`, `CVE_DELIVERY_FAILED` |
| Fallback for ordinary library logs | `COMPONENT_LOG`, `COMPONENT_EXCEPTION` |

## Correlation

A request starts with its `request_id` as its default `correlation_id`. A task run propagates one operation ID to its scans. Scheduled runs generate an operation ID and record the scheduler as the initiator. Scans store their correlation ID and a counter incremented on worker claims. Local and segment workers use these stored values, including when a job is reclaimed. A manually initiated repeat creates a new run. Report Builder stores the same operation ID when it queues a report and restores it while the worker generates the document. CVE delivery uses a stable export ID across delivery retries.

## Audit Log

Search by text in **Audit Log**, or expand **Filters** to narrow results by period, actor, action, event code, resource, outcome, request ID, correlation ID or source IP. Sorting and pagination are server-side. Select the **Audit Log** data source in **Report Builder** to choose columns and queue an XLSX, DOCX or PDF export. Audit reports use the same filter logic as the journal. Each report uses current data at the time the worker starts the query.

The original `GET /api/v1/audit` response remains an array. `GET /api/v1/audit/events` provides the paginated view. Audit entries are appended in the transaction for the associated change. The API offers no event edit or individual delete operation. The source IP is the validated address supplied to the ASGI request by the server, never a value read directly from an arbitrary forwarding header by the audit subsystem. Proxy trust follows the deployment's server configuration.

Example audit event:

```json
{"id":740,"timestamp":"2026-12-16T14:00:00+00:00","event_code":"ROLE_UPDATED","actor_type":"user","actor_id":14,"actor_name":"operator","action":"role.updated","resource_type":"role","resource_id":"3","resource_name":"Auditor","outcome":"success","request_id":"760a11f811f94d80824ecd53bb6be6f59","correlation_id":"760a11f811f94d80824ecd53bb6be6f59","source_ip":"192.0.2.10","metadata":{"changes":{"permissions":{"before":[],"after":["audit:read"]}}}}
```

| Operations | Coverage |
| --- | --- |
| Sessions and access | Registration and setup, sign-in success and credential failure, sign-out, password changes and permission denials. |
| Users and roles | Creation, approval, role and permission edits, access changes including blocking, role deletion. |
| Credentials | Create, update and delete, explicit task connection checks, local use and dispatch to a segment worker. Credential values are excluded. |
| Assets and projects | Asset create, update, enable, disable and delete, batch scan submission, project create, rename and delete. Asset group memberships follow tag edits. |
| Tasks | Create, edit and delete, run start, rerun, run cancellation and individual scan lifecycle. Schedule changes are recorded with task updates. |
| Software | Group creation, editing and deletion, rule changes and alias creation and deletion. |
| Reports | Template create, import, edit, copy and delete, export request, completion, failure and download. Ready reports include row and asset totals. Inventory JSON download is recorded separately. |

User deletion and dedicated asset import or bulk-edit workflows have no current application endpoint to instrument. Collector configuration, integration endpoints, system settings and retention policies are deployment settings. Changing environment files or Docker configuration outside Kage does not produce an application audit event.

## Scan Diagnostics

The task history includes active, completed and failed runs. Each target shows the result, timing, a safe failure reason and available diagnostics. The inventory views still show actual inventory results. A failed scan leaves the previous inventory observations available.

Protected TXT routes remain available at `/api/v1/scans/log.txt`, `/api/v1/scan-tasks/{task_id}/log.txt`, and `/api/v1/scan-tasks/{task_id}/runs/{run_id}/log.txt`. Target events also appear in task run details.

Example diagnostic stage:

```json
{"timestamp":"2026-12-16T14:00:00+00:00","correlation_id":"760a11f811f94d80824ecd53bb6be6f59","scan_id":391,"task_id":17,"asset_id":92,"collector_id":null,"stage":"authentication","status":"AUTH_FAILED","duration_ms":46,"reason_code":"AUTHENTICATION_FAILED","attempt":1,"protocol":"winrm"}
```

Reasons include `HOST_UNREACHABLE`, `CONNECTION_REFUSED`, `CONNECTION_TIMEOUT`, `AUTHENTICATION_FAILED`, `ACCESS_DENIED`, `UNSUPPORTED_OS`, `OS_DETECTION_FAILED`, `COMMAND_TIMEOUT`, `COLLECTION_FAILED`, `PARTIAL_COLLECTION`, `DATA_PARSE_FAILED`, `DATABASE_WRITE_FAILED`, `TASK_CANCELLED`, and `INTERNAL_ERROR`. Where an existing collector combines phases into one call, the diagnostic describes the phase actually measured. A port check is recorded where the connection-check profile explicitly tests it. There is no independent users and groups collector or availability probe for every full-inventory run.

## Retention and upgrade

Revision `0019_logging_context` adds audit actor and request context, indexes, durable scan and report correlation, and scan stage records. It preserves existing events, reports and scan history.

Revision `0020_audit_actors` restores known actors from older audit records. Events with no recorded identity show **Unknown**.

| Setting | Default | Effect |
| --- | --- | --- |
| `LOG_LEVEL` | `INFO` | Minimum technical log level. Also accepts DEBUG, WARNING, ERROR and CRITICAL. |
| `LOG_FORMAT` | `json` | Use `text` for explicitly configured local debugging. It uses the same sanitization. |
| `DOCKER_LOG_MAX_SIZE` | `50m` | Per-file rotation size. |
| `DOCKER_LOG_MAX_FILE` | `5` | Number of retained Docker log files per service. |
| `AUDIT_RETENTION_DAYS` | `0` | Disabled until explicitly configured. Set to `365` to apply the proposed retention. |
| `SCAN_DIAGNOSTICS_RETENTION_DAYS` | `0` | Disabled until explicitly configured. Set to `90` to expire diagnostic details while retaining the scan status and inventory snapshots. |

Timestamps are stored in UTC. The frontend displays local browser time. Retention runs periodically in bounded batches after it has been enabled.

```sh
docker compose build backend frontend
docker compose up -d --wait
docker compose exec backend alembic current
```

Startup applies the migration. For a manually managed backend run `alembic upgrade head` from the backend directory.

## Performance check

A disposable PostgreSQL 16.4 database was populated with 100,000 synthetic audit rows. With a warmed cache, `EXPLAIN (ANALYZE, BUFFERS)` showed approximately 0.045 ms for a Request ID lookup, 0.071 ms for the first 25 records filtered by time and action, and 0.378 ms to count that filtered result. PostgreSQL used the Request ID and timestamp indexes. These timings are SQL-plan execution times on the local fixture. Broad text searches may still scan matching portions of the table.

## Verification

The full PostgreSQL integration suite passed 79 tests. It checks JSON formatting, stack-frame redaction, request correlation, local and segment worker job context, idempotent result submission, audit filtering and permissions, retention, run cancellation, TXT and the report formats. The frontend production build and TypeScript check passed.

In an isolated Chromium run, filtering a 100,032-event journal returned 32 matching events. The Report Builder downloaded all 32 matching resource names in each of XLSX, DOCX and PDF. The browser fixture used synthetic audit events. Network scans against real endpoints were outside this verification.

## Files

- `.env.example`
- `README.md`
- `backend/alembic/versions/0019_logging_context.py`
- `backend/app/api/accounts.py`
- `backend/app/api/assets.py`
- `backend/app/api/audit.py`
- `backend/app/api/credentials.py`
- `backend/app/api/inventory_export.py`
- `backend/app/api/report_builder.py`
- `backend/app/api/scan_tasks.py`
- `backend/app/api/scans.py`
- `backend/app/api/software_registry.py`
- `backend/app/api/workers.py`
- `backend/app/collectors/windows/appx.py`
- `backend/app/collectors/windows/features.py`
- `backend/app/collectors/windows/filesystem.py`
- `backend/app/collectors/windows/msi.py`
- `backend/app/collectors/windows/pkgmgr.py`
- `backend/app/collectors/windows/registry.py`
- `backend/app/collectors/windows/services.py`
- `backend/app/collectors/windows/updates.py`
- `backend/app/connections/winrm.py`
- `backend/app/core/auth.py`
- `backend/app/core/config.py`
- `backend/app/core/logging.py`
- `backend/app/db/models.py`
- `backend/app/db/report_models.py`
- `backend/app/main.py`
- `backend/app/scheduler/scheduler.py`
- `backend/app/segment_worker.py`
- `backend/app/services/audit.py`
- `backend/app/services/audit_query.py`
- `backend/app/services/connection_check.py`
- `backend/app/services/cve_delivery.py`
- `backend/app/services/log_retention.py`
- `backend/app/services/report_engine.py`
- `backend/app/services/report_fields.py`
- `backend/app/services/report_jobs.py`
- `backend/app/services/report_output.py`
- `backend/app/services/scan_diagnostics.py`
- `backend/app/services/scan_queue.py`
- `backend/app/services/scan_service.py`
- `backend/app/services/task_results.py`
- `backend/tests/test_logging_workspace.py`
- `backend/tests/test_scan_queue_postgres.py`
- `docker-compose.yml`
- `docs/logging.md`
- `frontend/nginx.conf`
- `frontend/src/components/inventory/reportBuilder.ts`
- `frontend/src/components/scans/TaskDetails.tsx`
- `frontend/src/pages/Audit.tsx`
- `frontend/src/pages/ReportBuilder.tsx`
- `frontend/src/types/index.ts`
