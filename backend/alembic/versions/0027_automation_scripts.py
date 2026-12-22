"""Automation scripts module: saved scripts, their runs, and asset enrichment facts."""
from datetime import datetime, timezone

from alembic import op
import sqlalchemy as sa
from sqlalchemy import Column, Integer, MetaData, String, Table, Text, JSON, Boolean, DateTime

revision = "0027_automation_scripts"
down_revision = "0026_database_product_catalog"
branch_labels = None
depends_on = None

scripts = Table(
    "automation_scripts", MetaData(),
    Column("id", Integer, primary_key=True),
    Column("name", String(160)),
    Column("description", Text),
    Column("platform", String(32)),
    Column("interpreter", String(16)),
    Column("content", Text),
    Column("timeout", Integer),
    Column("enrich_rules", JSON),
    Column("built_in", Boolean),
    Column("created_at", DateTime(timezone=True)),
    Column("updated_at", DateTime(timezone=True)),
)

_LINUX_DISK_FULL = [{"pattern": r"\s(9[0-9]|100)%\s", "tag": "disk-full"}]
_LINUX_REBOOT = [{"pattern": r"REBOOT_REQUIRED", "tag": "reboot-required"}]
_LINUX_SERVICE_FAILED = [{"pattern": r"\S+\.service", "tag": "service-failed"}]
_WINDOWS_DISK_FULL = [{"pattern": r"PercentUsed\s*:\s*(9[0-9](?:\.\d+)?|100(?:\.\d+)?)", "tag": "disk-full"}]
_WINDOWS_REBOOT = [{"pattern": r"REBOOT_REQUIRED", "tag": "reboot-required"}]
_WINDOWS_SERVICE_STOPPED = [{"pattern": r"(?!^\s*$).+", "tag": "service-stopped"}]

BUILT_IN_SCRIPTS = [
    {
        "name": "Disk usage", "platform": "linux", "interpreter": "shell",
        "description": "df -hP по всем смонтированным разделам. Тег disk-full при заполнении диска на 90% и более.",
        "content": "df -hP", "timeout": 30, "enrich_rules": _LINUX_DISK_FULL,
    },
    {
        "name": "Uptime and load average", "platform": "linux", "interpreter": "shell",
        "description": "Время работы системы и средняя загрузка (uptime).",
        "content": "uptime", "timeout": 15, "enrich_rules": [],
    },
    {
        "name": "Top memory-consuming processes", "platform": "linux", "interpreter": "shell",
        "description": "15 процессов, потребляющих больше всего памяти.",
        "content": "ps aux --sort=-%mem | head -n 15", "timeout": 20, "enrich_rules": [],
    },
    {
        "name": "Failed systemd services", "platform": "linux", "interpreter": "shell",
        "description": "Список systemd-юнитов в состоянии failed. Тег service-failed, если список не пуст.",
        "content": "systemctl --failed --no-legend || true", "timeout": 20, "enrich_rules": _LINUX_SERVICE_FAILED,
    },
    {
        "name": "Pending reboot check", "platform": "linux", "interpreter": "shell",
        "description": "Проверка флага /var/run/reboot-required (Debian/Ubuntu). Тег reboot-required при наличии.",
        "content": (
            "if [ -f /var/run/reboot-required ]; then echo REBOOT_REQUIRED; "
            "cat /var/run/reboot-required.pkgs 2>/dev/null; else echo OK; fi"
        ),
        "timeout": 15, "enrich_rules": _LINUX_REBOOT,
    },
    {
        "name": "Disk usage", "platform": "windows", "interpreter": "powershell",
        "description": "Использование локальных дисков. Тег disk-full при заполнении диска на 90% и более.",
        "content": (
            "Get-CimInstance Win32_LogicalDisk -Filter \"DriveType=3\" | ForEach-Object {\n"
            "  [pscustomobject]@{\n"
            "    DeviceID = $_.DeviceID\n"
            "    SizeGB = [math]::Round($_.Size/1GB,1)\n"
            "    FreeGB = [math]::Round($_.FreeSpace/1GB,1)\n"
            "    PercentUsed = [math]::Round((($_.Size-$_.FreeSpace)/$_.Size)*100,1)\n"
            "  }\n"
            "} | Format-List | Out-String"
        ),
        "timeout": 30, "enrich_rules": _WINDOWS_DISK_FULL,
    },
    {
        "name": "Last boot time", "platform": "windows", "interpreter": "powershell",
        "description": "Время последней загрузки системы.",
        "content": "(Get-CimInstance Win32_OperatingSystem).LastBootUpTime", "timeout": 20, "enrich_rules": [],
    },
    {
        "name": "Stopped automatic services", "platform": "windows", "interpreter": "powershell",
        "description": "Службы с типом запуска Automatic, которые сейчас не запущены. Тег service-stopped, если список не пуст.",
        "content": (
            "Get-Service | Where-Object { $_.StartType -eq 'Automatic' -and $_.Status -ne 'Running' } "
            "| Select-Object -ExpandProperty Name"
        ),
        "timeout": 30, "enrich_rules": _WINDOWS_SERVICE_STOPPED,
    },
    {
        "name": "Pending reboot check", "platform": "windows", "interpreter": "powershell",
        "description": "Проверка типовых реестровых флагов ожидания перезагрузки. Тег reboot-required при наличии.",
        "content": (
            "$pending = $false\n"
            "if (Test-Path 'HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Component Based Servicing\\RebootPending') "
            "{ $pending = $true }\n"
            "if (Test-Path 'HKLM:\\SOFTWARE\\Microsoft\\Windows\\WindowsUpdate\\Auto Update\\RebootRequired') "
            "{ $pending = $true }\n"
            "if ($pending) { 'REBOOT_REQUIRED' } else { 'OK' }"
        ),
        "timeout": 20, "enrich_rules": _WINDOWS_REBOOT,
    },
]


def upgrade():
    op.create_table(
        "automation_scripts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("platform", sa.String(32), nullable=False),
        sa.Column("interpreter", sa.String(16), nullable=False, server_default="shell"),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("timeout", sa.Integer(), nullable=False, server_default="60"),
        sa.Column("enrich_rules", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("built_in", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("name", "platform", name="uq_automation_scripts_name_platform"),
    )
    op.create_index("ix_automation_scripts_name", "automation_scripts", ["name"])
    op.create_index("ix_automation_scripts_platform", "automation_scripts", ["platform"])

    op.create_table(
        "script_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("script_id", sa.Integer(), sa.ForeignKey("automation_scripts.id", ondelete="SET NULL")),
        sa.Column("script_name", sa.String(160), nullable=False),
        sa.Column("script_content", sa.Text(), nullable=False),
        sa.Column("asset_id", sa.Integer(), sa.ForeignKey("assets.id", ondelete="CASCADE"), nullable=False),
        sa.Column("credential_id", sa.Integer(), sa.ForeignKey("credentials.id", ondelete="SET NULL")),
        sa.Column("status", sa.String(32), nullable=False, server_default="RUNNING"),
        sa.Column("output", sa.Text()),
        sa.Column("error", sa.Text()),
        sa.Column("exit_code", sa.Integer()),
        sa.Column("enrichment", sa.JSON()),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_script_runs_script_id", "script_runs", ["script_id"])
    op.create_index("ix_script_runs_asset_id", "script_runs", ["asset_id"])
    op.create_index("ix_script_runs_status", "script_runs", ["status"])

    op.add_column("assets", sa.Column(
        "automation_facts", sa.JSON(), nullable=False, server_default=sa.text("'{}'"),
    ))

    now = datetime.now(timezone.utc)
    op.bulk_insert(scripts, [
        {**row, "built_in": True, "created_at": now, "updated_at": now} for row in BUILT_IN_SCRIPTS
    ])


def downgrade():
    op.drop_column("assets", "automation_facts")
    op.drop_table("script_runs")
    op.drop_table("automation_scripts")
