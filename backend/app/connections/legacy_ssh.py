"""Поддержка устаревших SSH-демонов (сетевое оборудование, старые Linux).

Такие устройства предлагают только SHA-1 алгоритмы обмена ключами
(diffie-hellman-group-exchange-sha1, diffie-hellman-group14-sha1,
diffie-hellman-group1-sha1), из-за чего современный клиент SSH/asyncssh
получает "no matching key exchange method found". asyncssh 2.x эти
алгоритмы поддерживает (они зарегистрированы), но в список по умолчанию
входят не все, а явный список kex_algs полностью заменяет дефолтный.

Поэтому при включённом флаге ``SSH_LEGACY_KEX=true`` формируем полный
список: стандартные алгоритмы asyncssh + недостающие legacy-алгоритмы
(legacy ставятся в конец, чтобы современные хосты продолжали договариваться
о сильных KEX). По умолчанию флаг выключен: поведение сканера не меняется.
"""
from asyncssh.kex import get_default_kex_algs

from app.core.config import settings

# Алгоритмы, которых может не быть в списке по умолчанию asyncssh.
_EXTRA_LEGACY_KEX = [
    "diffie-hellman-group-exchange-sha1",
    "diffie-hellman-group14-sha1",
    "diffie-hellman-group1-sha1",
]


def legacy_kex_algs() -> list[str] | None:
    if not settings.ssh_legacy_kex:
        return None
    algs = [alg.decode("ascii") for alg in get_default_kex_algs()]
    algs += [alg for alg in _EXTRA_LEGACY_KEX if alg not in algs]
    return algs
