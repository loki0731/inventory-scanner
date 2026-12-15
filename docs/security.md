# Security

- Secrets are encrypted at rest with AES-256-GCM.
- The encryption key is supplied only through `CREDENTIAL_ENCRYPTION_KEY` and is never stored in PostgreSQL.
- Browser users authenticate with a session cookie and are authorized by their assigned role.
- Integrations can use `Authorization: Bearer <API_TOKEN>` if an optional API token has been configured.
- The initial administrator is created through the one-time setup screen. Keep a fresh instance private until setup is complete.
- Credential responses never contain the encrypted secret.
- Logs and errors must not include credential values.
- Linux collection uses read-only commands and does not require root by design.
- Windows collection uses read-only PowerShell/CIM/registry/update queries and does not use `Win32_Product`.
- Production deployments should terminate TLS in a trusted reverse proxy or load balancer.

## Local accounts and roles

On the first visit, **Set up administrator** asks for a password and its confirmation for the fixed `administrator` username. Complete setup before exposing the application to other users. Anyone who can reach an uninitialized instance can complete this one-time step. Setup signs you in and closes permanently after success. An upgraded installation with an active access administrator goes straight to the normal sign-in screen.

Users can register from the sign-in screen, or an administrator can create their accounts under **Access management → Users → New user**. All new user accounts require approval. Under **Access management → Users → Review access**, assign a role and select **Approve sign-in**. Signed-in users can change their password from the sidebar. Integrations can authenticate directly against the API with a configured token.

The migration creates Administrator, Operator and Viewer roles. Use **Roles** to add or edit permissions by resource. A manage permission includes read access for that resource. Roles apply across the workspace, including all projects. The API token retains administrative access for integrations and recovery.

Browser sign-ins use an HTTP-only session cookie and expire after eight hours. For HTTPS deployments, set `SESSION_COOKIE_SECURE=true` before starting Docker Compose so browsers send the session cookie only over HTTPS.
