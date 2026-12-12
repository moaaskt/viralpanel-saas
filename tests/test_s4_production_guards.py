"""S4: a aplicação se recusa a iniciar com ENV=production e credenciais padrão."""

import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError

from viralpanel.config import DEFAULT_AUTH_SECRET_KEY, Settings

STRONG_DB = "postgresql+psycopg2://viraluser:uma-senha-forte-123@127.0.0.1:5432/viralpanel"


def test_production_with_default_db_password_refuses_to_start():
    """ENV=production + senha padrão do banco (viralpass) -> erro na subida."""
    with pytest.raises(ValidationError, match="senha padrão do banco"):
        Settings(env="production", _env_file=None)


def test_production_with_default_auth_secret_refuses_to_start():
    """ENV=production + AUTH_SECRET_KEY padrão -> erro na subida."""
    with pytest.raises(ValidationError, match="AUTH_SECRET_KEY padrão"):
        Settings(
            env="production",
            database_url=STRONG_DB,
            _env_file=None,
        )


def test_production_without_token_encryption_key_refuses_to_start():
    """ENV=production sem TOKEN_ENCRYPTION_KEY -> erro na subida (M2)."""
    with pytest.raises(ValidationError, match="TOKEN_ENCRYPTION_KEY"):
        Settings(
            env="production",
            database_url=STRONG_DB,
            auth_secret_key="um-segredo-forte-de-32-caracteres!!",
            _env_file=None,
        )


def test_production_with_strong_credentials_starts():
    """ENV=production com tudo forte sobe sem erro."""
    settings = Settings(
        env="production",
        database_url=STRONG_DB,
        auth_secret_key="um-segredo-forte-de-32-caracteres!!",
        token_encryption_key=Fernet.generate_key().decode(),
        _env_file=None,
    )
    assert settings.is_production is True


def test_development_with_defaults_still_starts():
    """Em desenvolvimento os padrões locais continuam valendo."""
    settings = Settings(_env_file=None)
    assert settings.is_production is False
    assert settings.auth_secret_key == DEFAULT_AUTH_SECRET_KEY


def test_gitignore_covers_celerybeat_schedule_variants():
    """celerybeat-schedule* cobre o arquivo com qualquer sufixo (.db, -shm...)."""
    from pathlib import Path

    gitignore = (Path(__file__).parent.parent / ".gitignore").read_text()
    assert "celerybeat-schedule*" in gitignore
