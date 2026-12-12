"""FastAPI application setup for ViralPanel."""

import os
from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from viralpanel.api.auth import get_current_user

from viralpanel.api.auth import router as auth_router
from viralpanel.api.routes import public_router as api_public_router
from viralpanel.api.routes import router as api_router
from viralpanel.config import get_settings
from viralpanel.observability.router import router as observability_router


def create_app() -> FastAPI:
    """Create and configure FastAPI application."""
    settings = get_settings()

    app = FastAPI(
        title="ViralPanel API",
        description="Painel de Controle e API do Pipeline Autônomo ViralPanel",
        version="0.1.0",
        docs_url="/docs",
        redoc_url="/redoc",
    )

    # CORS configuration for frontend
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],  # Permits local Vite frontend
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Rotas públicas: /health e o webhook do Telegram (segredo próprio).
    app.include_router(api_public_router, prefix="/api")
    # Login/logout/me (públicos; o resto da API exige sessão — S1).
    app.include_router(auth_router, prefix="/api/auth")
    # REST API + observabilidade: usuário autenticado em todas as rotas.
    app.include_router(
        api_router, prefix="/api", dependencies=[Depends(get_current_user)]
    )
    app.include_router(
        observability_router,
        prefix="/api",
        dependencies=[Depends(get_current_user)],
    )

    # Static media files serving (videos, audios, previews)
    storage_path = str(settings.storage_dir)
    if not os.path.exists(storage_path):
        os.makedirs(storage_path, exist_ok=True)

    app.mount("/media", StaticFiles(directory=storage_path), name="media")

    return app


app = create_app()
