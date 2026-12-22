"""Run a saved automation script on an asset over SSH/WinRM and persist the result.

Credential selection follows the rule requested for this feature: if the
caller doesn't explicitly pick a credential, fall back to the one already
tied to the asset (the same credential used for its inventory scans).
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

import asyncssh

from app.core.config import settings
from app.db.models import Asset, AutomationScript, Credential, ScriptRun
from app.services.errors import classify_error
from app.services.scan_service import ScanFailure, _connect_ssh, _create_winrm

logger = logging.getLogger(__name__)

# A script has its own timeout, but we never let a single run block the
# worker/request forever regardless of what's stored for it.
MAX_SCRIPT_TIMEOUT = 900


async def run_script(asset: Asset, script: AutomationScript, credential: Credential, secret: str) -> ScriptRun:
    """Execute `script` on `asset` using `credential` and return a populated ScriptRun.

    The caller is responsible for adding/flushing/committing the returned
    row (it isn't attached to a session here).
    """
    run = ScriptRun(
        script_id=script.id, script_name=script.name, script_content=script.content,
        asset_id=asset.id, credential_id=credential.id, status="RUNNING",
    )
    timeout = min(script.timeout, MAX_SCRIPT_TIMEOUT)
    connection = None
    status = "FAILED"
    output: str | None = None
    error: str | None = None
    exit_code: int | None = None
    try:
        if script.platform == "linux":
            connection = await _connect_ssh(asset, credential, secret)
        else:
            connection = _create_winrm(asset, credential, secret)
            await asyncio.wait_for(connection.connect(), settings.winrm_connect_timeout)
        output = await asyncio.wait_for(connection.run(script.content), timeout)
        status = "SUCCESS"
    except asyncssh.ProcessError as exc:
        # SSH ran the script but it exited non-zero: keep whatever it printed.
        output, error, exit_code, status = exc.stdout, exc.stderr or str(exc), exc.exit_status, "FAILED"
    except (TimeoutError, asyncio.TimeoutError):
        status, error = "TIMEOUT", f"Script did not finish within {timeout} seconds"
    except ScanFailure as exc:
        status, error = exc.status, exc.message
    except Exception as exc:
        status, error = classify_error(exc), str(exc)
    finally:
        if connection is not None:
            try:
                await connection.close()
            except Exception:
                logger.warning("Error closing connection after script run", exc_info=True)

    run.status, run.output, run.error, run.exit_code = status, output, error, exit_code
    run.finished_at = datetime.now(timezone.utc)
    return run
