"""Seed editable software-inventory groups for common antivirus products."""
from datetime import datetime, timezone

from alembic import op
from sqlalchemy.dialects.postgresql import insert

from app.db.software_registry import groups

revision = "0024_antivirus_product_groups"
down_revision = "0023_installed_app_inventory"
branch_labels = None
depends_on = None

# These are public product names used to classify existing installation records.
# The same group rules are editable in the software inventory UI.
PRODUCTS = (
    ("Kaspersky Endpoint Security", ("Kaspersky Endpoint Security", "Kaspersky Endpoint Security for Windows"),
     "https://www.kaspersky.com/small-to-medium-business-security/endpoint-windows"),
    ("Microsoft Defender Antivirus", ("Microsoft Defender Antivirus",),
     "https://learn.microsoft.com/en-us/windows/security/operating-system-security/virus-and-threat-protection/microsoft-defender-antivirus/"),
    ("ESET Endpoint Security", ("ESET Endpoint Security",),
     "https://help.eset.com/ees/11/en-US/"),
    ("ESET Endpoint Antivirus", ("ESET Endpoint Antivirus",),
     "https://www.eset.com/us/business/solutions/endpoint-protection/"),
    ("Bitdefender Endpoint Security Tools", ("Bitdefender Endpoint Security Tools",),
     "https://www.bitdefender.com/business/support/en/77212-376358-security-agents.html"),
    ("Sophos Endpoint", ("Sophos Endpoint",),
     "https://www.sophos.com/en-us/products/endpoint-security"),
    ("Symantec Endpoint Protection", ("Symantec Endpoint Protection", "Symantec Endpoint Security"),
     "https://www.broadcom.com/products/cybersecurity/endpoint/end-user"),
    ("Dr.Web Security Space", ("Dr.Web Security Space",),
     "https://download.drweb.com/security_space/?lng=en"),
)


def upgrade():
    now = datetime.now(timezone.utc)
    rows = [{
        "name": f"AV · {name}",
        "description": f"Installed product inventory label. Product documentation: {reference}",
        "color": "#64748b",
        "definition": {
            "asset_label": True, "type": "dynamic", "logic": "OR",
            "products": [], "vendors": [],
            "rules": [{"field": "name", "operator": "equals", "values": list(names), "exclude": False}],
        },
        "created_at": now,
        "updated_at": now,
    } for name, names, reference in PRODUCTS]
    op.get_bind().execute(insert(groups).values(rows).on_conflict_do_nothing(index_elements=[groups.c.name]))


def downgrade():
    # Keep user-editable software groups and their customizations on downgrade.
    pass
