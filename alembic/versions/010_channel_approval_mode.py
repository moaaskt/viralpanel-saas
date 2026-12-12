"""aprovacao por canal (E4)

Revision ID: 010
Revises: 009
Create Date: 2026-12-12 00:00:00.000000

Aprovação por canal: cada canal escolhe o modo de aprovação e, no modo
automático, o score mínimo do vídeo. ``telegram_chat_id`` por canal
permite que o pedido de aprovação (modo manual) vá para o chat do dono
do canal, em vez do único ``TELEGRAM_CHAT_ID`` global. Padrão:
``manual`` (a "regra de ouro" — nada publica sem aprovação — continua
valendo até o dono do canal mudar explicitamente).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# Revision identifiers, used by Alembic.
revision: str = "010"
down_revision: Union[str, None] = "009"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Adiciona approval_mode, auto_min_score e telegram_chat_id a channels."""
    op.add_column(
        "channels",
        sa.Column(
            "approval_mode",
            sa.String(16),
            nullable=False,
            server_default="manual",
        ),
    )
    op.add_column(
        "channels",
        sa.Column("auto_min_score", sa.Float(), nullable=True),
    )
    op.add_column(
        "channels",
        sa.Column("telegram_chat_id", sa.String(64), nullable=True),
    )


def downgrade() -> None:
    """Remove as colunas de aprovação por canal."""
    op.drop_column("channels", "telegram_chat_id")
    op.drop_column("channels", "auto_min_score")
    op.drop_column("channels", "approval_mode")
