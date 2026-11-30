"""
0004_winrm_transport: разделение use_https и verify_tls в credentials

Раньше verify_tls использовался и как признак HTTPS, и как флаг проверки
сертификата — это одно поле делало две вещи.

После миграции:
  use_https   — использовать HTTPS/5986 (False = HTTP/5985)
  verify_tls  — проверять сертификат (имеет смысл только при use_https=True)

Existing rows: все существующие credentials получают use_https=False,
verify_tls=False — то есть HTTP/5985 без проверки сертификата.
Это безопасный дефолт: если кто-то уже настроил HTTPS — ему нужно
вручную поставить use_https=True через API.
"""
from alembic import op
import sqlalchemy as sa

revision = "0004_winrm_transport"
down_revision = "0003_v2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("credentials", sa.Column(
        "use_https",
        sa.Boolean(),
        nullable=False,
        server_default="false",
    ))
    # verify_tls теперь дефолт False (раньше был True, но без use_https
    # это поле не имело смысла)
    op.alter_column(
        "credentials",
        "verify_tls",
        server_default="false",
    )


def downgrade() -> None:
    op.drop_column("credentials", "use_https")
    op.alter_column(
        "credentials",
        "verify_tls",
        server_default="true",
    )
