# Inventory Scanner

![Inventory Scanner — Asset & Software Inventory](frontend/src/assets/backstage.png)

Inventory Scanner collects hardware and software inventory from Linux hosts over SSH and Windows hosts over WinRM. Use the web interface to register hosts, run scans on demand or on a schedule, review changes, and export inventory for manual import into CVE-Monitor.

| Platform | Connection | Examples of collected data |
| --- | --- | --- |
| Linux | SSH with a password or private key | System information and packages from dpkg, RPM, or APK |
| Windows | WinRM with a password | System information, installed applications, Windows features, services, and updates |

The scanner uses read-only collection commands. When a host is unreachable or authentication fails, its last successful inventory is preserved.

## Quick start

You need Docker with the Compose plugin, Python 3 to generate local secrets, and network access from the scanner to the SSH or WinRM endpoints of the hosts you want to inventory.

Copy the environment template if you are setting up the project for the first time.

```sh
cp .env.example .env
python3 -c 'import base64, secrets; print("CREDENTIAL_ENCRYPTION_KEY=" + base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())'
```

Set the generated encryption key in `.env`. If an integration requires bearer authentication, set a separate random `API_TOKEN` and use `Authorization: Bearer <API_TOKEN>`. The backend uses `CREDENTIAL_ENCRYPTION_KEY` to encrypt stored SSH and WinRM credentials. Keep the key available when restarting the scanner or restoring its database. [Security details](docs/security.md)

```sh
docker compose up --build -d
docker compose ps
```

Compose starts PostgreSQL, the FastAPI backend, and the React interface served by Nginx. The backend applies database migrations at startup, and PostgreSQL stores data in a named volume. [Architecture and scan queue](docs/architecture.md)

| Service | Local address |
| --- | --- |
| Web interface | <http://localhost:3000> |
| API documentation | <http://localhost:8000/docs> |
| API health | <http://localhost:8000/health> |
| Database readiness | <http://localhost:8000/ready> |

## Run your first scan

1. Set up the first administrator on the first visit, then sign in with that account.
2. In **Credentials**, create an entry for your host. Use `ssh_password` or `ssh_private_key` for Linux, or `winrm_password` for Windows. For `ssh_private_key`, provide the contents of the private key.
3. In **Assets**, add the host and select its credential. Start a scan from the asset list.
4. In **Scans**, check the job status and collector results. Open **Inventory** to review the collected software and changes.

## Export inventory

Open **Inventory Export** to download a schema-validated JSON file for manual import into CVE-Monitor. The file uses inventory schema version `1.0`. [Export contract](docs/cve-monitor-integration.md) · [JSON Schema](docs/schemas/inventory-export-1.0.json) · [Example export](docs/examples/inventory-export-1.0.json)

## Development and tests

Run the backend suite with Python 3.12.

```sh
cd backend
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m pytest -q
```

To include the PostgreSQL integration tests, set `TEST_DATABASE_URL` to a test database whose user can create schemas. [Integration test setup](docs/architecture.md#scan-jobs)

Build the frontend with Node.js 22.

```sh
cd frontend
npm install
npm run build
```

With the Compose stack running, verify the export download through Nginx from the repository root.

```sh
node --env-file=.env --test frontend/tests/export-nginx.test.mjs
```

Set `INVENTORY_TEST_URL` if the web interface is available at an address other than `http://127.0.0.1:3000`.

## Local accounts and roles

On the first visit, **Set up administrator** asks for a password and its confirmation for the fixed `administrator` username. Complete setup before exposing the application to other users. Anyone who can reach an uninitialized instance can complete this one-time step. Setup signs you in and closes permanently after success. An upgraded installation with an active access administrator goes straight to the normal sign-in screen.

Users can register from the sign-in screen, or an administrator can create their accounts under **Access management → Users → New user**. All new user accounts require approval. Under **Access management → Users → Review access**, assign a role and select **Approve sign-in**. Signed-in users can change their password from the sidebar. **Use API token** is shown after setup only when an API token is configured.

The migration creates Administrator, Operator and Viewer roles. Use **Roles** to add or edit permissions by resource. A manage permission includes read access for that resource. Roles apply across the workspace, including all projects. The API token retains administrative access for integrations and recovery.

Browser sign-ins use an HTTP-only session cookie and expire after eight hours. For HTTPS deployments, set `SESSION_COOKIE_SECURE=true` before starting Docker Compose so browsers send the session cookie only over HTTPS.
