"""Campaign authorization policy: default deny, scope resolved from the server session.

* GM = owner of the campaign's workspace. Player = account with an *active* membership.
* A campaign the actor cannot access is reported exactly like a nonexistent one (404).
* A known campaign but a disallowed action is 403.
Membership and character assignment never grant access to GM records.
"""

import uuid
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.orm import Session

from loreforge_api.campaigns.models import Campaign, Membership
from loreforge_api.errors import ApiError
from loreforge_api.identity.models import Workspace


class CampaignRole(StrEnum):
    GM = "gm"
    PLAYER = "player"


class CampaignAction(StrEnum):
    VIEW = "campaign.view"  # GM: full view; player: published projection only
    MANAGE_MEMBERS = "members.manage"
    MANAGE_INVITATIONS = "invitations.manage"
    MANAGE_CHARACTERS = "characters.manage"
    VIEW_OWN_CHARACTERS = "characters.view_own"
    MANAGE_LORE = "lore.manage"  # GM-private source content
    MANAGE_PUBLICATIONS = "publications.manage"  # preview/publish/republish/audience/unpublish
    MANAGE_ASSETS = "assets.manage"  # upload/list/fetch raw (GM-private) assets
    VIEW_PUBLISHED = "publications.view"  # player: only publications addressed to them
    ROLL_DICE = "rolls.create"  # server roll or manual report; player: own/assigned only
    VIEW_ALL_ROLLS = "rolls.view_all"  # GM: every roll; a player lists only their own
    MANAGE_ENCOUNTERS = "encounters.manage"  # create, read, every combat command (GM only)


_ALLOWED: dict[CampaignRole, frozenset[CampaignAction]] = {
    CampaignRole.GM: frozenset(CampaignAction),
    CampaignRole.PLAYER: frozenset(
        {
            CampaignAction.VIEW,
            CampaignAction.VIEW_OWN_CHARACTERS,
            CampaignAction.VIEW_PUBLISHED,
            CampaignAction.ROLL_DICE,
        }
    ),
}

NOT_FOUND = ApiError(404, "not_found", "The requested resource was not found.")
FORBIDDEN = ApiError(403, "forbidden", "You are not allowed to perform this action.")


@dataclass(frozen=True)
class CampaignAccess:
    campaign: Campaign
    role: CampaignRole
    membership_id: uuid.UUID | None


def resolve_campaign_access(
    db: Session, actor_account_id: uuid.UUID, campaign_id: uuid.UUID
) -> CampaignAccess:
    """The actor's role in the campaign, or 404 if the actor has none."""
    row = db.execute(
        select(Campaign, Workspace.owner_account_id)
        .join(Workspace, Workspace.id == Campaign.workspace_id)
        .where(Campaign.id == campaign_id)
    ).one_or_none()
    if row is None:
        raise NOT_FOUND
    campaign, owner_id = row
    if owner_id == actor_account_id:
        return CampaignAccess(campaign, CampaignRole.GM, None)
    membership_id = db.scalar(
        select(Membership.id).where(
            Membership.campaign_id == campaign_id,
            Membership.account_id == actor_account_id,
            Membership.status == "active",
        )
    )
    if membership_id is None:
        raise NOT_FOUND
    return CampaignAccess(campaign, CampaignRole.PLAYER, membership_id)


def authorize(access: CampaignAccess, action: CampaignAction) -> None:
    if action not in _ALLOWED[access.role]:
        raise FORBIDDEN
