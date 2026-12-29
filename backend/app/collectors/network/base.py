"""Общие утилиты парсинга для коллекторов сетевого оборудования."""
from __future__ import annotations

import re

from app.collectors.base import Collector
from app.normalization.device import Record

_CONTROL_RE = re.compile(r"[\x00-\x1f]")


def clean(value) -> str | None:
    """Привести значение к строке, пригодной для Record (без управляющих
    символов, с обрезкой длины и пустых значений -> None)."""
    if value is None:
        return None
    text = _CONTROL_RE.sub("", str(value)).strip()
    return text[:160] or None


def row(**fields) -> Record | None:
    """Собрать одну строку таблицы, отбросив пустые поля. None, если строка пуста."""
    data = {}
    for key, value in fields.items():
        cleaned = clean(value)
        if cleaned is not None:
            data[clean(key)] = cleaned
    return data or None


def split_table(text: str, min_columns: int = 2) -> list[list[str]]:
    """Разбить простую CLI-таблицу (колонки через 2+ пробела) на список строк-токенов.

    Подходит для большинства "show ... brief/status"-команд, где заголовок
    и строки данных выровнены пробелами, а не табуляцией.
    """
    rows = []
    for line in text.splitlines():
        line = line.rstrip()
        if not line.strip():
            continue
        cells = [cell for cell in re.split(r" {2,}|\t+", line.strip()) if cell]
        if len(cells) >= min_columns:
            rows.append(cells)
    return rows


class NetworkCollector(Collector):
    """Базовый класс вендор-специфичных коллекторов сетевого оборудования.

    В отличие от Linux/Windows, здесь один коллектор за один проход
    заполняет весь контракт DeviceObservation (hardware/interfaces/
    transceivers/power_supplies/batteries), т.к. у большинства вендоров эти
    данные добываются набором связанных команд одной CLI-сессии.
    """

    name = "network.hardware"
