"""Criptografia dos tokens por canal (M2): Fernet com chave em variável de ambiente.

A chave vem de ``TOKEN_ENCRYPTION_KEY`` (S4 a exige em produção). Em
desenvolvimento, sem a variável, uma chave efêmera é gerada e guardada só
em memória — os tokens cifrados com ela não sobrevivem a um reinício, o
que é aceitável fora de produção e evita travar o desenvolvimento local.

NUNCA logar o valor cifrado nem o decifrado: o módulo só opera sobre
strings e não emite log nenhum com conteúdo de token.
"""

from __future__ import annotations

import logging

from cryptography.fernet import Fernet, InvalidToken

from viralpanel.config import get_settings

logger = logging.getLogger(__name__)

_fernet: Fernet | None = None


def get_fernet() -> Fernet:
    """Fernet da chave configurada (ou efêmera em dev)."""
    global _fernet
    if _fernet is not None:
        return _fernet
    settings = get_settings()
    key = settings.token_encryption_key
    if not key:
        if settings.is_production:
            raise ValueError(
                "TOKEN_ENCRYPTION_KEY não definida em produção (S4)."
            )
        key = Fernet.generate_key().decode()
        logger.warning(
            "TOKEN_ENCRYPTION_KEY não definida: usando chave efêmera em "
            "memória; tokens cifrados não sobrevivem ao reinício."
        )
    _fernet = Fernet(key.encode("utf-8") if isinstance(key, str) else key)
    return _fernet


def reset_fernet_cache() -> None:
    """Limpa o cache (só para testes com chaves diferentes)."""
    global _fernet
    _fernet = None


def encrypt_token(plaintext: str | None) -> str | None:
    """Cifra um token; None passa direto. O resultado nunca é o texto puro."""
    if plaintext is None:
        return None
    return get_fernet().encrypt(plaintext.encode("utf-8")).decode("utf-8")


def decrypt_token(ciphertext: str | None) -> str | None:
    """Decifra um token; None passa direto. Levanta ValueError se inválido."""
    if ciphertext is None:
        return None
    try:
        return get_fernet().decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise ValueError("Token cifrado inválido ou chave diferente.") from exc
