"""canais (M1)

Revision ID: 005
Revises: 004
Create Date: 2026-12-12 00:00:00.000000

Cria a tabela ``channels``: um canal liga um nicho a uma grade de
horários e a um conjunto de contas de rede (ver M2/connections).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# Revision identifiers, used by Alembic.
revision: str = "005"
down_revision: Union[str, None] = "004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    """Create channels table."""
    op.create_table(
        "channels",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "tenant_id", sa.String(36), sa.ForeignKey("tenants.id"), nullable=False
        ),
        sa.Column("niche_id", sa.String(64), nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column(
            "timezone", sa.String(64), nullable=False, server_default="America/Sao_Paulo"
        ),
        sa.Column("schedule", sa.JSON(), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("updated_at", TS, nullable=False),
    )
    op.create_index(op.f("ix_channels_tenant_id"), "channels", ["tenant_id"], unique=False)
    op.create_index(op.f("ix_channels_niche_id"), "channels", ["niche_id"], unique=False)


def downgrade() -> None:
    """Drop channels table."""
    op.drop_index(op.f("ix_channels_niche_id"), table_name="channels")
    op.drop_index(op.f("ix_channels_tenant_id"), table_name="channels")
    op.drop_table("channels")
