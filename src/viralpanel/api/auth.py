"""Autenticação da API (S1): JWT em cookie HttpOnly + papéis owner/viewer.

O token vai no cookie ``vp_access_token`` (HttpOnly, Secure em produção,
SameSite=lax) e também é aceito no header ``Authorization: Bearer`` para
clientes que não usam cookie. Senhas com PBKDF2-HMAC-SHA256 (stdlib).

Papéis mínimos do plano: ``owner`` (tudo) e ``viewer`` (só leitura).
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from viralpanel.config import get_settings
from viralpanel.database import get_db_session
from viralpanel.models import DEFAULT_TENANT_ID, Tenant, User

AUTH_COOKIE = "vp_access_token"
ROLES = ("owner", "viewer")
_PBKDF2_ITERATIONS = 200_000


def hash_password(password: str, salt: str | None = None) -> str:
    """Hash PBKDF2-HMAC-SHA256: ``pbkdf2_sha256$<salt hex>$<hash hex>``."""
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), bytes.fromhex(salt), _PBKDF2_ITERATIONS
    )
    return f"pbkdf2_sha256${salt}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    """Compara a senha com o hash armazenado (tempo constante)."""
    try:
        _, salt, expected = stored.split("$")
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt), _PBKDF2_ITERATIONS
        )
    except Exception:
        return False
    return hmac.compare_digest(digest.hex(), expected)


def create_access_token(user: User, settings=None) -> str:
    """JWT de sessão: sub=user.id, tenant_id e role embutidos."""
    settings = settings or get_settings()
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user.id,
        "tenant_id": user.tenant_id,
        "role": user.role,
        "iat": now,
        "exp": now + timedelta(hours=settings.auth_token_ttl_hours),
    }
    return jwt.encode(payload, settings.auth_secret_key, algorithm="HS256")


def _token_from_request(request: Request) -> str | None:
    cookie = request.cookies.get(AUTH_COOKIE)
    if cookie:
        return cookie
    auth = request.headers.get("Authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip() or None
    return None


def get_current_user(
    request: Request, db: Session = Depends(get_db_session)
) -> User:
    """Dependência de autenticação: 401 sem token válido.

    O usuário é carregado do banco a cada requisição (revogação por
    remoção do usuário; o tenant/role sempre refletem o cadastro).
    """
    settings = get_settings()
    token = _token_from_request(request)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Autenticação necessária.",
        )
    try:
        payload = jwt.decode(
            token, settings.auth_secret_key, algorithms=["HS256"]
        )
    except jwt.PyJWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token inválido ou expirado.",
        ) from None
    user = db.get(User, payload.get("sub"))
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Usuário não encontrado.",
        )
    return user


def try_get_current_user(
    request: Request, db: Session = Depends(get_db_session)
) -> User | None:
    """Como ``get_current_user``, mas devolve None em vez de levantar 401.

    Usado por rotas que aceitam mais de uma forma de autorização (ex.:
    /media aceita sessão OU assinatura — S3).
    """
    try:
        return get_current_user(request, db)
    except HTTPException:
        return None


def require_owner(user: User = Depends(get_current_user)) -> User:
    """Dependência de escrita: só ``owner``; ``viewer`` recebe 403."""
    if user.role != "owner":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Apenas o dono pode executar esta ação.",
        )
    return user


def ensure_bootstrap_admin(db: Session) -> User | None:
    """Cria o owner inicial a partir de ADMIN_EMAIL/ADMIN_PASSWORD (M3).

    Chamado no login quando o e-mail ainda não existe: a primeira
    implantação de dono único ganha seu usuário sem comando manual.
    Sem as variáveis, nada é criado. Idempotente.
    """
    settings = get_settings()
    if not settings.admin_email or not settings.admin_password:
        return None
    existing = db.scalar(select(User).where(User.email == settings.admin_email))
    if existing is not None:
        return existing
    tenant = db.get(Tenant, DEFAULT_TENANT_ID)
    if tenant is None:
        tenant = Tenant(id=DEFAULT_TENANT_ID, name="Zunto")
        db.add(tenant)
        db.flush()
    user = User(
        tenant_id=tenant.id,
        email=settings.admin_email,
        password_hash=hash_password(settings.admin_password),
        role="owner",
    )
    db.add(user)
    db.commit()
    return user


# ------------------------------------------------------------------ endpoints


class LoginRequest(BaseModel):
    email: str
    password: str


class UserResponse(BaseModel):
    id: str
    email: str
    role: str
    tenant_id: str


def _user_to_response(user: User) -> UserResponse:
    return UserResponse(
        id=user.id, email=user.email, role=user.role, tenant_id=user.tenant_id
    )


def _set_auth_cookie(response: Response, token: str) -> None:
    settings = get_settings()
    response.set_cookie(
        AUTH_COOKIE,
        token,
        max_age=settings.auth_token_ttl_hours * 3600,
        httponly=True,
        secure=settings.is_production,
        samesite="lax",
        path="/",
    )


router = APIRouter(tags=["auth"])


@router.post("/login", response_model=UserResponse)
def login(body: LoginRequest, response: Response, db: Session = Depends(get_db_session)):
    """Login por e-mail/senha; devolve o usuário e grava o cookie de sessão."""
    user = db.scalar(select(User).where(User.email == body.email))
    if user is None:
        # Bootstrap do primeiro dono (só quando ADMIN_* está configurado).
        user = ensure_bootstrap_admin(db)
        if user is None or user.email != body.email:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="E-mail ou senha inválidos.",
            )
    if not verify_password(body.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="E-mail ou senha inválidos.",
        )
    _set_auth_cookie(response, create_access_token(user))
    return _user_to_response(user)


@router.post("/logout")
def logout(response: Response) -> dict:
    """Encerra a sessão limpando o cookie."""
    response.delete_cookie(AUTH_COOKIE, path="/")
    return {"ok": True}


@router.get("/me", response_model=UserResponse)
def me(user: User = Depends(get_current_user)) -> UserResponse:
    """Usuário da sessão atual (usado pelo front para o guarda de rota)."""
    return _user_to_response(user)
