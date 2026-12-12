"""contexto da publicacao (E6)

Revision ID: 012
Revises: 011
Create Date: 2026-12-12 00:00:00.000000

Decisão E6 (opção A — gravar, não só enriquecer na leitura): a
publicação passa a guardar ``channel_id``, ``hook``, ``voice`` e
``avatar`` (``niche`` já existe desde a 004). O histórico fica estável
mesmo se o roteiro mudar depois, e a tela de Publicações filtra por
nicho e canal com paginação no banco, sem precisar montar a cadeia
Asset -> Script em Python para cada linha.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# Revision identifiers, used by Alembic.
revision: str = "012"
down_revision: Union[str, None] = "011"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Adiciona channel_id, hook, voice e avatar a publications."""
    op.add_column(
        "publications",
        sa.Column("channel_id", sa.String(36), nullable=True),
    )
    op.add_column(
        "publications",
        sa.Column("hook", sa.Text(), nullable=True),
    )
    op.add_column(
        "publications",
        sa.Column("voice", sa.String(256), nullable=True),
    )
    op.add_column(
        "publications",
        sa.Column("avatar", sa.String(256), nullable=True),
    )
    op.create_index(
        op.f("ix_publications_channel_id"),
        "publications",
        ["channel_id"],
        unique=False,
    )


def downgrade() -> None:
    """Remove o contexto gravado em publications."""
    op.drop_index(op.f("ix_publications_channel_id"), table_name="publications")
    op.drop_column("publications", "avatar")
    op.drop_column("publications", "voice")
    op.drop_column("publications", "hook")
    op.drop_column("publications", "channel_id")
