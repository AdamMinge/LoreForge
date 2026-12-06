"""Application factory. Run with ``uvicorn loreforge_api.main:create_app --factory``."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from loreforge_api import health
from loreforge_api.config import Settings
from loreforge_api.db import make_engine
from loreforge_api.errors import install_error_handling

API_PREFIX = "/api/v1"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    expose_docs = settings.environment != "production"
    engine = make_engine(settings)  # lazy: no connection is opened here

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        engine.dispose()

    app = FastAPI(
        title="Loreforge API",
        version="0.0.0",
        openapi_url=f"{API_PREFIX}/openapi.json" if expose_docs else None,
        docs_url=f"{API_PREFIX}/docs" if expose_docs else None,
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.engine = engine
    install_error_handling(app)
    app.include_router(health.router, prefix=API_PREFIX)
    return app
