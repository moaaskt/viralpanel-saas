"""indice composto em publications (E5)

Revision ID: 011
Revises: 010
Create Date: 2026-12-12 00:00:00.000000

Índice composto (platform, status, scheduled_for): a ocupação de slots
da grade (``_occupied_publication_slots``) e a tela de Publicações
filtram por plataforma + status + horário. Sem ele, a leitura varre a
tabela inteira — aceitável com 100 linhas, não com 100 mil.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# Revision identifiers, used by Alembic.
revision: str = "011"
down_revision: Union[str, None] = "010"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INDEX_NAME = "ix_publications_platform_status_scheduled_for"


def upgrade() -> None:
    """Cria o índice composto em publications."""
    op.create_index(
        INDEX_NAME,
        "publications",
        ["platform", "status", "scheduled_for"],
        unique=False,
    )


def downgrade() -> None:
    """Remove o índice composto de publications."""
    op.drop_index(INDEX_NAME, table_name="publications")
