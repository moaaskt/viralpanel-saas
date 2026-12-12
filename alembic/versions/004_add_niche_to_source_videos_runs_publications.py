"""add niche column to source_videos, runs and publications (B1)

Revision ID: 004
Revises: 003
Create Date: 2026-12-12 00:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# Revision identifiers, used by Alembic.
revision: str = "004"
down_revision: Union[str, None] = "003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add indexed ``niche`` column to source_videos, runs and publications."""
    op.add_column(
        "source_videos",
        sa.Column("niche", sa.String(length=64), nullable=True),
    )
    op.create_index(op.f("ix_source_videos_niche"), "source_videos", ["niche"], unique=False)
    op.add_column(
        "runs",
        sa.Column("niche", sa.String(length=64), nullable=True),
    )
    op.create_index(op.f("ix_runs_niche"), "runs", ["niche"], unique=False)
    op.add_column(
        "publications",
        sa.Column("niche", sa.String(length=64), nullable=True),
    )
    op.create_index(
        op.f("ix_publications_niche"), "publications", ["niche"], unique=False
    )


def downgrade() -> None:
    """Remove ``niche`` columns."""
    op.drop_index(op.f("ix_publications_niche"), table_name="publications")
    with op.batch_alter_table("publications") as batch_op:
        batch_op.drop_column("niche")

    op.drop_index(op.f("ix_runs_niche"), table_name="runs")
    with op.batch_alter_table("runs") as batch_op:
        batch_op.drop_column("niche")

    op.drop_index(op.f("ix_source_videos_niche"), table_name="source_videos")
    with op.batch_alter_table("source_videos") as batch_op:
        batch_op.drop_column("niche")
