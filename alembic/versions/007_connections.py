"""connections por canal (M2)

Revision ID: 007
Revises: 006
Create Date: 2026-12-12 00:00:00.000000

Cria a tabela ``connections``: uma conexão por (canal, plataforma), com
tokens guardados cifrados (Fernet) em ``access_token``/``refresh_token``.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# Revision identifiers, used by Alembic.
revision: str = "007"
down_revision: Union[str, None] = "006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    """Create connections table."""
    op.create_table(
        "connections",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "channel_id", sa.String(36), sa.ForeignKey("channels.id"), nullable=False
        ),
        sa.Column("platform", sa.String(32), nullable=False),
        sa.Column("access_token", sa.Text(), nullable=True),
        sa.Column("refresh_token", sa.Text(), nullable=True),
        sa.Column("expires_at", TS, nullable=True),
        sa.Column("scope", sa.String(512), nullable=True),
        sa.Column("account_id", sa.String(128), nullable=True),
        sa.Column(
            "status", sa.String(16), nullable=False, server_default="active"
        ),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("updated_at", TS, nullable=False),
        sa.UniqueConstraint(
            "channel_id", "platform", name="uq_connections_channel_platform"
        ),
    )
    op.create_index(
        op.f("ix_connections_channel_id"), "connections", ["channel_id"], unique=False
    )
    op.create_index(
        op.f("ix_connections_platform"), "connections", ["platform"], unique=False
    )
    op.create_index(
        op.f("ix_connections_status"), "connections", ["status"], unique=False
    )


def downgrade() -> None:
    """Drop connections table."""
    op.drop_index(op.f("ix_connections_status"), table_name="connections")
    op.drop_index(op.f("ix_connections_platform"), table_name="connections")
    op.drop_index(op.f("ix_connections_channel_id"), table_name="connections")
    op.drop_table("connections")
