"""
ЗАГЛУШКА. Точка будущей кастомизации выгрузки профиля "vulnerability_scan"
в CVE Monitor.

Важно: базовая доставка в CVE Monitor УЖЕ работает и ничего здесь не ждёт —
`app/services/cve_delivery.py` отправляет туда JSON-снэпшот инвентаризации
для КАЖДОГО успешного скана (любого профиля), как только настроен
`CVE_MONITOR_IMPORT_URL` (см. app/core/config.py). Третий тип сканирования
("vulnerability_scan") сейчас технически ничем не отличается от обычной
полной инвентаризации (full_inventory) — тот же сбор данных, тот же
снэпшот, та же автоматическая доставка.

Чего здесь пока нет и что предстоит добавить:
  - выборочная/обогащённая полезная нагрузка именно для этого профиля
    (например, более плотный snapshot с CPE/версиями для CVE-матчинга,
    или отдельный ресурс CVE Monitor API под vulnerability-сканы, а не
    под общий inventory-импорт);
  - планирование/частота именно для этого профиля отдельно от обычной
    инвентаризации;
  - результат матчинга уязвимостей, если CVE Monitor будет его возвращать
    синхронно или отдавать отдельным колбэком.

Этот модуль существует, чтобы зафиксировать точку интеграции и чтобы
вызывающий код не нужно было потом переписывать — сейчас функция ничего
не делает (NotImplementedError, перехватывается и логируется вызывающей
стороной, скан при этом не падает).
"""
import logging

from app.core.logging import event
from app.db.models import Asset, InventorySnapshot

logger = logging.getLogger(__name__)


class VulnerabilityExportNotImplemented(NotImplementedError):
    pass


async def export_vulnerability_snapshot(asset: Asset, snapshot: InventorySnapshot) -> None:
    """Заглушка. Пока намеренно не реализовано — см. докстринг модуля."""
    raise VulnerabilityExportNotImplemented(
        "Custom CVE Monitor export for the vulnerability_scan profile is not implemented yet; "
        "the generic inventory snapshot delivery (app.services.cve_delivery) already covers this asset."
    )


async def maybe_export_vulnerability_snapshot(asset: Asset, snapshot: InventorySnapshot, profile: str) -> None:
    """Безопасная обёртка для вызова из scan_service: не реализовано — просто
    отмечаем это в логе и идём дальше, не трогая результат скана."""
    if profile != "vulnerability_scan":
        return
    try:
        await export_vulnerability_snapshot(asset, snapshot)
    except VulnerabilityExportNotImplemented:
        event(logger, logging.DEBUG, "VULNERABILITY_EXPORT_STUB", "Custom CVE Monitor export not implemented yet",
              asset_id=asset.id, scan_id=snapshot.scan_id)
