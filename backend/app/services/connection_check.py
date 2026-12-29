"""Run a read-only diagnostic with the credential used for inventory."""
import asyncio
import json
from time import monotonic

from app.core.config import settings
from app.core.security import decrypt_secret
from app.db.models import Asset, Credential
from app.services.errors import classify_error
from app.services.scan_service import _create_ssh, _create_winrm, _create_network_ssh

STAGES = ("connection", "authentication", "command", "parse")
_LIMIT = asyncio.Semaphore(5)
_WINDOWS_COMMAND = r'@{hostname=[System.Net.Dns]::GetHostName()} | ConvertTo-Json -Compress'


async def _open_tcp(host: str, port: int, timeout: float) -> None:
    _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
    writer.close()
    await writer.wait_closed()


def parse_identity(platform: str, response: str) -> str:
    if platform == "windows":
        identity = json.loads(response)
        hostname = identity.get("hostname") if isinstance(identity, dict) else None
    else:
        hostname = response.strip()
    if not isinstance(hostname, str) or not hostname or len(hostname) > 255 or any(c.isspace() for c in hostname):
        raise ValueError("Invalid host identity")
    return hostname


async def check_connection(asset: Asset, credential: Credential, *, secret: str | None = None) -> dict:
    stages = []
    hostname = None
    async with _LIMIT:
        stage = "connection"
        started = monotonic()
        connection = None
        try:
            secret = secret if secret is not None else decrypt_secret(credential.encrypted_secret)
            make_connection = (
                _create_winrm if asset.platform == "windows"
                else _create_network_ssh if asset.platform == "network" else _create_ssh
            )
            connection = make_connection(asset, credential, secret)
            timeout = settings.winrm_connect_timeout if asset.platform == "windows" else settings.ssh_connect_timeout
            await _open_tcp(asset.ip_address, connection.port, timeout)
            stages.append({"stage": stage, "status": "SUCCESS", "duration_ms": round((monotonic() - started) * 1000)})

            stage, started = "authentication", monotonic()
            await connection.connect()
            stages.append({"stage": stage, "status": "SUCCESS", "duration_ms": round((monotonic() - started) * 1000)})

            stage, started = "command", monotonic()
            if asset.platform == "windows":
                response = await connection.run(_WINDOWS_COMMAND)
            elif asset.platform == "network":
                # Приглашение CLI (и hostname из него) уже получено при
                # установлении интерактивной SSH-сессии — отдельной команды не требуется.
                response = connection.hostname or ""
            else:
                response = await connection.run("hostname")
            stages.append({"stage": stage, "status": "SUCCESS", "duration_ms": round((monotonic() - started) * 1000)})

            stage, started = "parse", monotonic()
            hostname = parse_identity(asset.platform, response)
            stages.append({"stage": stage, "status": "SUCCESS", "duration_ms": round((monotonic() - started) * 1000)})
        except Exception as exc:
            code = getattr(exc, "status", None) or classify_error(exc)
            reason = ("CONNECTION_REFUSED" if isinstance(exc, ConnectionRefusedError) else
                      "CONNECTION_TIMEOUT" if stage in {"connection", "authentication"} and code == "TIMEOUT" else
                      "DATA_PARSE_FAILED" if stage == "parse" else None)
            stages.append({"stage": stage, "status": code, "duration_ms": round((monotonic() - started) * 1000),
                           "reason_code": reason})
            stages += [{"stage": name, "status": "SKIPPED", "duration_ms": None} for name in STAGES[len(stages):]]
        finally:
            if connection is not None:
                try:
                    await connection.close()
                except Exception:
                    pass
    return {"ip_address": asset.ip_address, "credential_id": credential.id, "hostname": hostname, "stages": stages}
