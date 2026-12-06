"""Shared API schema base classes."""

from pydantic import BaseModel, ConfigDict


class StrictRequest(BaseModel):
    """Request bodies reject unexpected fields (allowlisted schemas)."""

    model_config = ConfigDict(extra="forbid")
