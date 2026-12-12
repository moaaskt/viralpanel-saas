"""nichos editáveis (M4)

Revision ID: 007
Revises: 006
Create Date: 2026-12-12 00:00:00.000000

Cria a tabela ``niches`` e a semeia com os nichos padrão de
``config/niches.yaml`` (o YAML continua sendo o conjunto padrão; depois
daqui, a tela/API edita a tabela). Se o YAML não for encontrado no
momento da migração, a tabela é criada vazia e a API usa o YAML como
fallback em tempo de execução.
"""

from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# Revision identifiers, used by Alembic.
revision: str = "007"
down_revision: Union[str, None] = "006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TS = sa.DateTime(timezone=True)


def _seed_niches() -> None:
    """Insere os nichos do YAML; silencioso se o arquivo não existir."""
    try:
        import yaml
    except ImportError:
        return
    yaml_path = Path(__file__).resolve().parents[2] / "config" / "niches.yaml"
    if not yaml_path.exists():
        return
    raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8")) or {}
    niches_table = sa.table(
        "niches",
        sa.column("id", sa.String(64)),
        sa.column("display_name", sa.String(128)),
        sa.column("tema", sa.JSON()),
        sa.column("tom_da_voz", sa.Text()),
        sa.column("cor_da_legenda", sa.String(7)),
        sa.column("avatar", sa.JSON()),
        sa.column("legenda", sa.JSON()),
        sa.column("created_at", TS),
        sa.column("updated_at", TS),
    )
    now = datetime.now(timezone.utc)
    for item in raw.get("nichos", []):
        tema = item.get("tema") or {}
        op.execute(
            niches_table.insert().values(
                id=str(item["id"]),
                display_name=str(item.get("display_name") or item["id"]),
                tema={
                    "topicos": [str(t) for t in tema.get("topicos", [])],
                    "hashtags": [str(h) for h in tema.get("hashtags", [])],
                    "buscas": [str(b) for b in tema.get("buscas", [])],
                },
                tom_da_voz=str(item.get("tom_da_voz") or ""),
                cor_da_legenda=str(
                    item.get("cor_da_legenda") or "#FFD400"
                ),
                avatar=item.get("avatar") or {},
                legenda=item.get("legenda") or {},
                created_at=now,
                updated_at=now,
            )
        )


def upgrade() -> None:
    """Create niches table and seed it from config/niches.yaml."""
    op.create_table(
        "niches",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("display_name", sa.String(128), nullable=False),
        sa.Column("tema", sa.JSON(), nullable=True),
        sa.Column("tom_da_voz", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "cor_da_legenda", sa.String(7), nullable=False, server_default="#FFD400"
        ),
        sa.Column("avatar", sa.JSON(), nullable=True),
        sa.Column("legenda", sa.JSON(), nullable=True),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("updated_at", TS, nullable=False),
    )
    _seed_niches()


def downgrade() -> None:
    """Drop niches table."""
    op.drop_table("niches")
