"""
SSH-соединение для сетевого оборудования (коммутаторы, маршрутизаторы, МСЭ и т.п.).

В отличие от Linux/Windows, SSH-демон сетевого оборудования почти никогда не
предоставляет exec-канал ("ssh host command") — только интерактивный CLI
("ssh host" -> приглашение "hostname#"). Поэтому вместо asyncssh.conn.run()
здесь открывается псевдотерминал (create_process без команды) и команды
отправляются построчно, а результат читается до появления следующего
приглашения командной строки.

Это соединение не знает, какой именно это вендор — определением вендора
занимается отдельный коллектор (app.collectors.network.detect), который
после распознавания сохраняет его в атрибуте .vendor для последующих
вендор-специфичных коллекторов.
"""
import asyncio
import re

import asyncssh

from .base import Connection
from .legacy_ssh import legacy_kex_algs

# Приглашение CLI обычно выглядит как "hostname#", "hostname>", "hostname(config)#"
# или вложенные "[hostname] "-формы (Huawei). Хвост строки после всех ESC-последовательностей.
_PROMPT_RE = re.compile(r"[\r\n]?([\w.\-:/@\[\]() ]{1,80}[>#])\s*$")
_MORE_RE = re.compile(r"--\s?[Mm]ore\s?--|---[- ]?[Mm]ore[- ]?---|[Pp]ress any key to continue")
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


class NetworkSSHConnection(Connection):
    """Интерактивная SSH-сессия к CLI сетевого устройства."""

    def __init__(self, host, port, username, password=None, private_key=None,
                 timeout=10, command_timeout=30):
        self.host, self.port, self.username = host, port, username
        self.password, self.private_key = password, private_key
        self.timeout, self.command_timeout = timeout, command_timeout
        self.conn = None
        self.process = None
        self.prompt: str | None = None
        self.hostname: str | None = None
        # Заполняется NetworkDetectCollector после распознавания платформы.
        self.vendor: str | None = None

    async def connect(self):
        kwargs = {
            "host": self.host, "port": self.port, "username": self.username,
            "connect_timeout": self.timeout, "known_hosts": None,
        }
        if self.password is not None:
            kwargs["password"] = self.password
        if self.private_key is not None:
            kwargs["client_keys"] = [asyncssh.import_private_key(self.private_key)]
        if kex := legacy_kex_algs():
            kwargs["kex_algs"] = kex
        self.conn = await asyncssh.connect(**kwargs)
        # command=None -> запрос shell-сессии с псевдотерминалом вместо exec-канала
        self.process = await self.conn.create_process(
            term_type="vt100", term_size=(512, 50), encoding="utf-8", errors="replace",
        )
        banner = await self._read_until_prompt()
        self._capture_prompt(banner)
        return self

    async def run(self, command: str) -> str:
        """Отправить одну команду CLI и вернуть её вывод (без эхо и приглашения)."""
        if not self.process:
            raise RuntimeError("Network SSH connection is not established")
        self.process.stdin.write(command + "\n")
        raw = await self._read_until_prompt()
        return self._strip_echo(raw, command)

    async def disable_paging(self, command: str) -> None:
        """Выполнить вендор-специфичную команду отключения постраничного вывода.

        Ошибки игнорируются: на некоторых платформах команда может быть
        недоступна данной учётной записи, но инвентаризация не должна падать
        из-за этого — просто придётся обрабатывать "--More--" построчно.
        """
        try:
            await self.run(command)
        except Exception:
            pass

    async def close(self):
        if self.process:
            try:
                self.process.stdin.write_eof()
            except Exception:
                pass
            try:
                self.process.close()
            except Exception:
                pass
        if self.conn:
            self.conn.close()
            await self.conn.wait_closed()
        self.conn = self.process = None

    # ------------------------------------------------------------------

    async def _read_until_prompt(self) -> str:
        buffer = ""
        loop = asyncio.get_event_loop()
        deadline = loop.time() + self.command_timeout
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise TimeoutError("Timed out waiting for the device prompt")
            chunk = await asyncio.wait_for(self.process.stdout.read(4096), timeout=remaining)
            if not chunk:
                break
            buffer += chunk
            tail = buffer[-120:]
            if _MORE_RE.search(tail):
                # Снимаем постраничный баннер из буфера и просим следующую страницу.
                buffer = _MORE_RE.sub("", buffer)
                self.process.stdin.write(" ")
                continue
            if _PROMPT_RE.search(buffer[-200:]):
                break
        return _ANSI_RE.sub("", buffer)

    def _strip_echo(self, text: str, command: str) -> str:
        lines = text.splitlines()
        if lines and command.strip() and command.strip() in lines[0]:
            lines = lines[1:]
        if lines:
            match = _PROMPT_RE.search(lines[-1])
            if match and lines[-1].strip() == match.group(1).strip():
                lines = lines[:-1]
            else:
                lines[-1] = _PROMPT_RE.sub("", lines[-1])
        return "\n".join(lines).strip("\r\n")

    def _capture_prompt(self, banner: str) -> None:
        lines = [line for line in _ANSI_RE.sub("", banner).splitlines() if line.strip()]
        if not lines:
            return
        last = lines[-1].strip()
        match = re.search(r"([\w.\-:/@]{1,80})[>#]\s*$", last)
        if match:
            self.prompt = last
            self.hostname = match.group(1).lstrip("<[").rstrip(">]")
