"""Store the supplied security product catalog as reference data."""
import csv
from pathlib import Path

from alembic import op
from sqlalchemy import Column, MetaData, String, Table

revision = "0025_security_product_catalog"
down_revision = "0024_antivirus_product_groups"
branch_labels = None
depends_on = None

catalog = Table(
    "security_product_catalog", MetaData(),
    Column("product_name", String(255), primary_key=True),
    Column("vendor", String(255), primary_key=True),
)


def upgrade():
    catalog.create(op.get_bind())
    source = Path(__file__).resolve().parents[2] / "app/services/security_products.csv"
    with source.open(encoding="utf-8", newline="") as stream:
        products = list(csv.DictReader(stream))
    op.bulk_insert(catalog, products)


def downgrade():
    op.drop_table(catalog.name)
