"""tenants e users + tenant_id nas tabelas existentes (M3)

Revision ID: 004
Revises: 003
Create Date: 2026-12-12 00:00:00.000000

Cria as tabelas ``tenants`` e ``users`` e adiciona ``tenant_id`` em
``source_videos``, ``scripts``, ``assets``, ``publications`` e ``runs``.
As linhas existentes são atribuídas ao tenant padrão de dono único
(``tenant-default``, Zunto), para a implantação atual continuar
funcionando sem migração de dados manual.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# Revision identifiers, used by Alembic.
revision: str = "004"
down_revision: Union[str, None] = "003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TS = sa.DateTime(timezone=True)
DEFAULT_TENANT_ID = "tenant-default"
TENANT_TABLES = ("source_videos", "scripts", "assets", "publications", "runs")


def upgrade() -> None:
    """Create tenants/users and add tenant_id columns with backfill."""
    op.create_table(
        "tenants",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("created_at", TS, nullable=False),
    )
    op.create_table(
        "users",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "tenant_id", sa.String(36), sa.ForeignKey("tenants.id"), nullable=False
        ),
        sa.Column("email", sa.String(256), nullable=False, unique=True),
        sa.Column("password_hash", sa.String(256), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("created_at", TS, nullable=False),
    )
    op.create_index(op.f("ix_users_tenant_id"), "users", ["tenant_id"], unique=False)

    # Tenant padrão da implantação de dono único (Zunto).
    op.execute(
        sa.text(
            "INSERT INTO tenants (id, name, created_at) "
            "VALUES (:id, :name, CURRENT_TIMESTAMP)"
        ).bindparams(id=DEFAULT_TENANT_ID, name="Zunto")
    )

    for table in TENANT_TABLES:
        op.add_column(
            table,
            sa.Column("tenant_id", sa.String(length=36), nullable=True),
        )
        op.execute(
            sa.text(f"UPDATE {table} SET tenant_id = :tid").bindparams(
                tid=DEFAULT_TENANT_ID
            )
        )
        op.create_index(
            op.f(f"ix_{table}_tenant_id"), table, ["tenant_id"], unique=False
        )


def downgrade() -> None:
    """Remove tenant_id columns and drop users/tenants."""
    for table in TENANT_TABLES:
        op.drop_index(op.f(f"ix_{table}_tenant_id"), table_name=table)
        op.drop_column(table, "tenant_id")

    op.drop_index(op.f("ix_users_tenant_id"), table_name="users")
    op.drop_table("users")
    op.drop_table("tenants")
