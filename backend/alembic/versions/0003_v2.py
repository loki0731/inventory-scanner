"""
0003_v2: поля для CVE-матчинга и расширенной системной информации

- software.version_upstream  — upstream-версия без дистрибутивных суффиксов
- software.source_package    — source-пакет (к нему привязаны CVE)
- software.purl              — Package URL (OSV.dev, GHSA)
- software.architecture index расширен (уже есть в uq constraint)

revision: 0003_v2
"""
from alembic import op
import sqlalchemy as sa

revision = "0003_v2"
down_revision = "0002_v1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Новые поля в software
    op.add_column("software", sa.Column(
        "version_upstream", sa.String(512), nullable=True,
    ))
    op.add_column("software", sa.Column(
        "source_package", sa.String(512), nullable=True,
    ))
    op.add_column("software", sa.Column(
        "purl", sa.String(1024), nullable=True,
    ))

    # Индекс для быстрого поиска по PURL (CVE-матчинг)
    op.create_index("ix_software_purl", "software", ["purl"])

    # Индекс для поиска по source_package (группировка binary → source)
    op.create_index("ix_software_source_package", "software", ["source_package"])


def downgrade() -> None:
    op.drop_index("ix_software_source_package", table_name="software")
    op.drop_index("ix_software_purl", table_name="software")
    op.drop_column("software", "purl")
    op.drop_column("software", "source_package")
    op.drop_column("software", "version_upstream")
