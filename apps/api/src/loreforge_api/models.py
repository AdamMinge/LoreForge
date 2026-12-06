"""Imports every ORM module so ``Base.metadata`` is complete (Alembic, tests)."""

from loreforge_api import audit
from loreforge_api.campaigns import models as campaign_models
from loreforge_api.identity import models as identity_models

__all__ = ["audit", "campaign_models", "identity_models"]
