"""Helpers de autenticação para os testes da API (S1/M3).

Cada fixture de cliente dos testes existentes semeia um owner e faz login;
o cookie HttpOnly do TestClient autentica as chamadas seguintes.
"""

from viralpanel.api.auth import hash_password
from viralpanel.models import DEFAULT_TENANT_ID, Tenant, User

OWNER_EMAIL = "owner@viralpanel.local"
OWNER_PASSWORD = "senha-forte-123"
VIEWER_EMAIL = "viewer@viralpanel.local"
VIEWER_PASSWORD = "senha-forte-123"


def seed_tenant_and_user(
    db_session,
    email: str = OWNER_EMAIL,
    password: str = OWNER_PASSWORD,
    role: str = "owner",
    tenant_id: str = DEFAULT_TENANT_ID,
    tenant_name: str = "Zunto",
) -> User:
    """Cria o tenant (se faltar) e um usuário; devolve o usuário."""
    tenant = db_session.get(Tenant, tenant_id)
    if tenant is None:
        tenant = Tenant(id=tenant_id, name=tenant_name)
        db_session.add(tenant)
        db_session.flush()
    user = User(
        tenant_id=tenant.id,
        email=email,
        password_hash=hash_password(password),
        role=role,
    )
    db_session.add(user)
    db_session.commit()
    return user


def login_client(client, email: str = OWNER_EMAIL, password: str = OWNER_PASSWORD):
    """POST /api/auth/login; falha o teste se não autenticar."""
    resp = client.post("/api/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    return resp


def authed_client(client, db_session, **kwargs):
    """Semeia o owner e loga o cliente; devolve o usuário criado."""
    user = seed_tenant_and_user(db_session, **kwargs)
    login_client(client)
    return user
