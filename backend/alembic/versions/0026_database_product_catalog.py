"""Reference catalog and installed database-server software labels."""
from datetime import datetime, timezone

from alembic import op
from sqlalchemy import Column, MetaData, String, Table, Text
from sqlalchemy.dialects.postgresql import insert

from app.db.software_registry import groups

revision = "0026_database_product_catalog"
down_revision = "0025_security_product_catalog"
branch_labels = None
depends_on = None

catalog = Table(
    "database_product_catalog", MetaData(),
    Column("product_name", String(255), primary_key=True),
    Column("publisher", String(255), nullable=False),
    Column("description", Text, nullable=False),
)

# Exact public server product names or registered server package names.
# General-purpose clients, libraries, tools and embedded database products
# do not establish that server software has been installed.
PRODUCTS = (
    ("PostgreSQL", "PostgreSQL Global Development Group", "Relational database",
     ("PostgreSQL", "PostgreSQL Server", "postgresql-server")),
    ("Microsoft SQL Server", "Microsoft", "Relational database",
     ("Microsoft SQL Server", "Microsoft SQL Server 2016", "Microsoft SQL Server 2017",
      "Microsoft SQL Server 2019", "Microsoft SQL Server 2022", "Microsoft SQL Server 2025")),
    ("MySQL Server", "Oracle", "Relational database",
     ("MySQL Server", "MySQL Community Server", "MySQL Enterprise Server", "mysql-server", "mysql-community-server")),
    ("MariaDB Server", "MariaDB", "Relational database",
     ("MariaDB Server", "MariaDB Community Server", "MariaDB Enterprise Server", "mariadb-server")),
    ("Oracle Database", "Oracle", "Relational database",
     ("Oracle Database", "Oracle Database 19c", "Oracle Database 21c", "Oracle Database 23ai")),
    ("IBM Db2 Server", "IBM", "Relational database",
     ("IBM Db2 Server", "IBM Db2 Advanced Edition", "IBM Db2 Standard Edition")),
    ("Firebird Server", "Firebird Project", "Relational database server",
     ("Firebird Server", "Firebird Database Server")),
    ("MongoDB Server", "MongoDB", "Document database",
     ("MongoDB Server", "MongoDB Community Server", "MongoDB Enterprise Server")),
    ("Redis Server", "Redis", "Key-value database server",
     ("Redis Server", "redis-server")),
    ("ClickHouse Server", "ClickHouse", "Analytical database",
     ("ClickHouse Server", "clickhouse-server")),
    ("Apache Cassandra", "Apache Software Foundation", "Wide-column database",
     ("Apache Cassandra",)),
    ("Apache CouchDB", "Apache Software Foundation", "Document database",
     ("Apache CouchDB",)),
)


def upgrade():
    bind = op.get_bind()
    catalog.create(bind)
    op.bulk_insert(catalog, [
        {"product_name": name, "publisher": publisher, "description": description}
        for name, publisher, description, _ in PRODUCTS
    ])
    now = datetime.now(timezone.utc)
    rows = [{
        "name": f"DB · {name}",
        "description": f"{description}. Inventory label based on registered server software.",
        "color": "#64748b",
        "definition": {
            "asset_label": True, "type": "dynamic", "logic": "AND",
            "products": [], "vendors": [],
            "rules": [
                {"field": "name", "operator": "equals", "values": list(names), "exclude": False},
                {"field": "sources", "operator": "equals", "values": ["registry", "msi", "dpkg", "rpm", "apk"],
                 "exclude": False},
            ],
        },
        "created_at": now,
        "updated_at": now,
    } for name, _, description, names in PRODUCTS]
    bind.execute(insert(groups).values(rows).on_conflict_do_nothing(index_elements=[groups.c.name]))


def downgrade():
    # Keep editable software groups and their customizations on downgrade.
    op.drop_table(catalog.name)
