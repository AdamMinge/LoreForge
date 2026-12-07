"""Imports every ORM module so ``Base.metadata`` is complete (Alembic, tests)."""

from loreforge_api import audit
from loreforge_api.ai import models as ai_models
from loreforge_api.assets import models as asset_models
from loreforge_api.campaigns import models as campaign_models
from loreforge_api.identity import models as identity_models
from loreforge_api.lore import models as lore_models
from loreforge_api.mechanics import models as mechanics_models
from loreforge_api.operations import models as operation_models
from loreforge_api.publication import models as publication_models

__all__ = [
    "ai_models",
    "asset_models",
    "audit",
    "campaign_models",
    "identity_models",
    "lore_models",
    "mechanics_models",
    "operation_models",
    "publication_models",
]
