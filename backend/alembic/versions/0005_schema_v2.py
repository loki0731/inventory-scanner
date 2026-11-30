"""
0005_schema_v2: расширение для Windows-коллекторов этапов 1–7

Новые поля в inventory_snapshots:
  - services_count    — кол-во обнаруженных сервисов
  - features_count    — кол-во установленных Windows Features/Capabilities
  - drivers_count     — кол-во OEM-драйверов

Новые поля в inventory_events:
  - source_package    — source-пакет (для группировки CVE)
  - new_version_upstream — upstream-версия нового значения
  - old_version_upstream — upstream-версия старого значения
  - purl              — PURL для прямого матчинга

Изменения в software:
  - source теперь может содержать: registry | appx | msi | winget |
    chocolatey | scoop | filesystem | service | windows_feature |
    windows_capability | driver | dpkg | rpm | apk
  (колонка уже VARCHAR(128) — достаточно)
"""
from alembic import op
import sqlalchemy as sa

revision = "0005_schema_v2"
down_revision = "0004_winrm_transport"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # inventory_snapshots: счётчики новых источников
    op.add_column("inventory_snapshots", sa.Column("services_count",  sa.Integer(), nullable=True))
    op.add_column("inventory_snapshots", sa.Column("features_count",  sa.Integer(), nullable=True))
    op.add_column("inventory_snapshots", sa.Column("drivers_count",   sa.Integer(), nullable=True))

    # inventory_events: полные данные для CVE-трекинга
    op.add_column("inventory_events", sa.Column("source_package",        sa.String(512), nullable=True))
    op.add_column("inventory_events", sa.Column("old_version_upstream",  sa.String(512), nullable=True))
    op.add_column("inventory_events", sa.Column("new_version_upstream",  sa.String(512), nullable=True))
    op.add_column("inventory_events", sa.Column("purl",                  sa.String(1024), nullable=True))

    # Индексы для быстрого поиска событий по purl и source_package
    op.create_index("ix_inv_events_purl",           "inventory_events", ["purl"])
    op.create_index("ix_inv_events_source_package", "inventory_events", ["source_package"])


def downgrade() -> None:
    op.drop_index("ix_inv_events_source_package", table_name="inventory_events")
    op.drop_index("ix_inv_events_purl",           table_name="inventory_events")
    op.drop_column("inventory_events", "purl")
    op.drop_column("inventory_events", "new_version_upstream")
    op.drop_column("inventory_events", "old_version_upstream")
    op.drop_column("inventory_events", "source_package")
    op.drop_column("inventory_snapshots", "drivers_count")
    op.drop_column("inventory_snapshots", "features_count")
    op.drop_column("inventory_snapshots", "services_count")
