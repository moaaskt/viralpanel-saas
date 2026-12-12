"""unicidade composta (url + niche) em source_videos

Revision ID: 009
Revises: 008
Create Date: 2026-12-12 00:00:00.000000

Troca a unicidade global de ``source_videos.url`` por uma unicidade
composta (``url`` + ``niche``): um vídeo coletado num nicho pode ser
reaproveitado noutro nicho. No SQLite, o constraint único da coluna
(criado pela 001) não tem nome; o ``naming_convention`` do batch dá a
ele o nome ``uq_source_videos_url`` para poder removê-lo. No
PostgreSQL, o nome padrão é ``source_videos_url_key``.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# Revision identifiers, used by Alembic.
revision: str = "009"
down_revision: Union[str, None] = "008"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CONSTRAINT_NAME = "uq_source_videos_url_niche"
OLD_URL_UNIQUE_NAME = "uq_source_videos_url"
# Dá nome ao constraint único sem nome da 001 (SQLite) no batch.
NAMING_CONVENTION = {"uq": "uq_%(table_name)s_%(column_0_name)s"}


def upgrade() -> None:
    """Troca UNIQUE(url) por UNIQUE(url, niche)."""
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        with op.batch_alter_table(
            "source_videos", recreate="always", naming_convention=NAMING_CONVENTION
        ) as batch_op:
            batch_op.drop_constraint(OLD_URL_UNIQUE_NAME, type_="unique")
            batch_op.create_unique_constraint(CONSTRAINT_NAME, ["url", "niche"])
    else:
        op.drop_constraint("source_videos_url_key", "source_videos", type_="unique")
        op.create_unique_constraint(
            CONSTRAINT_NAME, "source_videos", ["url", "niche"]
        )


def downgrade() -> None:
    """Volta para UNIQUE(url). Falha se houver (url, niche) duplicados."""
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        with op.batch_alter_table(
            "source_videos", recreate="always", naming_convention=NAMING_CONVENTION
        ) as batch_op:
            batch_op.drop_constraint(CONSTRAINT_NAME, type_="unique")
            # Nomeado (a 001 criava sem nome); funcionalmente idêntico.
            batch_op.create_unique_constraint(OLD_URL_UNIQUE_NAME, ["url"])
    else:
        op.drop_constraint(CONSTRAINT_NAME, "source_videos", type_="unique")
        op.create_unique_constraint(
            "source_videos_url_key", "source_videos", ["url"]
        )
