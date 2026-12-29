"""Парсер CLI-таблиц, выровненных пробелами (используется несколькими вендорами)."""
from __future__ import annotations

import re

from .base import split_table


def parse_loose_table(text: str, min_columns: int = 2) -> list[dict]:
    """Таблица вида "Port  Name  Status  Vlan": первая строка — заголовок,
    остальные — данные. Число колонок в данных часто не совпадает с
    заголовком (переносы, "рваные" последние колонки вроде Cisco
    "Speed"/"Type", у Juniper отсутствующий Proto/Local для half-duplex
    интерфейсов и т.п.) — поэтому колонки сопоставляются позиционно
    (zip), лишнее или недостающее просто обрезается по короткой стороне."""
    rows = split_table(text, min_columns=1)
    if len(rows) < 2:
        return []
    header = [cell.lower().replace(" ", "_").replace("/", "_") for cell in rows[0]]
    result = []
    for cells in rows[1:]:
        if len(cells) < min_columns:
            continue
        result.append(dict(zip(header, cells)))
    return result


_HEADER_TOKEN_RE = re.compile(r"\S+(?:\s\S+)*?(?=\s{2,}|$)")


def parse_fixed_width_table(text: str, min_columns: int = 2) -> list[dict]:
    """Таблица, где колонки нарезаются по позициям заголовка, а не по
    числу пробельных токенов в каждой строке данных.

    Это надёжнее, чем whitespace-сплит (parse_loose_table), для команд
    вроде "show interfaces status"/"display interface brief", где
    значение одной из средних колонок (чаще всего Name/Description)
    часто пустое — из-за чего число токенов "съезжает" и данные
    попадают не в те ключи. Колонка здесь — это срез строки данных от
    начала одного заголовка до начала следующего, независимо от того,
    пусто там или нет.
    """
    lines = [line for line in text.splitlines() if line.strip()]
    if len(lines) < 2:
        return []
    header_line = lines[0]
    tokens = list(_HEADER_TOKEN_RE.finditer(header_line))
    if len(tokens) < min_columns:
        return []
    starts = [m.start() for m in tokens]
    names = [header_line[m.start():m.end()].strip().lower().replace(" ", "_").replace("/", "_")
             for m in tokens]
    result = []
    for line in lines[1:]:
        values = []
        for i, start in enumerate(starts):
            end = starts[i + 1] if i + 1 < len(starts) else len(line)
            values.append(line[start:end].strip() if start < len(line) else "")
        result.append(dict(zip(names, values)))
    return result
