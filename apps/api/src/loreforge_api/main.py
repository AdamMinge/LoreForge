"""Application factory. Run with ``uvicorn loreforge_api.main:create_app --factory``."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI

from loreforge_api import health
from loreforge_api.ai import routes as ai_routes
from loreforge_api.ai.gateway import provider_for
from loreforge_api.assets import routes as asset_routes
from loreforge_api.assets.storage import AssetStore
from loreforge_api.campaigns import routes as campaign_routes
from loreforge_api.config import Settings
from loreforge_api.db import make_engine
from loreforge_api.errors import install_error_handling
from loreforge_api.identity import routes as identity_routes
from loreforge_api.identity.passwords import PasswordService
from loreforge_api.identity.throttle import SlidingWindowLimiter
from loreforge_api.lore import routes as lore_routes
from loreforge_api.mechanics import routes as mechanics_routes
from loreforge_api.mechanics.rules.dice import SystemDice
from loreforge_api.publication import player_routes as handout_routes
from loreforge_api.publication import routes as publication_routes
from loreforge_api.security import require_trusted_origin

_FIFTEEN_MINUTES = 15 * 60

API_PREFIX = "/api/v1"


def _configure_logging() -> None:
    """Application logs (already redacted at the source) go to stderr at INFO, once."""
    logger = logging.getLogger("loreforge_api")
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(levelname)s %(name)s %(message)s"))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)


def create_app(settings: Settings | None = None) -> FastAPI:
    _configure_logging()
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
        dependencies=[Depends(require_trusted_origin)],
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.passwords = PasswordService(settings.password_hash_profile)
    app.state.asset_store = AssetStore(settings.asset_dir)
    app.state.dice = SystemDice()  # the only production source of randomness for rolls
    app.state.ai = provider_for(settings)  # the API only checks availability; the worker calls it
    app.state.limiters = {
        "login_email_client": SlidingWindowLimiter(5, _FIFTEEN_MINUTES),
        "login_email": SlidingWindowLimiter(50, _FIFTEEN_MINUTES),
        "login_ip": SlidingWindowLimiter(30, _FIFTEEN_MINUTES),
        "redeem_ip": SlidingWindowLimiter(10, _FIFTEEN_MINUTES),
        "requests_account": SlidingWindowLimiter(settings.requests_per_minute, 60),
    }
    install_error_handling(app)
    app.include_router(health.router, prefix=API_PREFIX)
    app.include_router(identity_routes.router, prefix=API_PREFIX)
    app.include_router(campaign_routes.router, prefix=API_PREFIX)
    app.include_router(lore_routes.router, prefix=API_PREFIX)
    app.include_router(publication_routes.router, prefix=API_PREFIX)
    app.include_router(handout_routes.router, prefix=API_PREFIX)
    app.include_router(asset_routes.router, prefix=API_PREFIX)
    app.include_router(mechanics_routes.router, prefix=API_PREFIX)
    app.include_router(ai_routes.router, prefix=API_PREFIX)
    return app
