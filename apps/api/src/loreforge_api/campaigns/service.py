"""Campaign domain services. Callers own the transaction (services flush, never commit)."""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from loreforge_api import audit
from loreforge_api.campaigns.models import (
    Campaign,
    CharacterAssignment,
    Invitation,
    Membership,
    PlayerCharacter,
)
from loreforge_api.campaigns.policy import (
    FORBIDDEN,
    NOT_FOUND,
    CampaignAccess,
    CampaignAction,
    CampaignRole,
    authorize,
    resolve_campaign_access,
)
from loreforge_api.config import Settings
from loreforge_api.errors import ApiError
from loreforge_api.identity.models import Account, Workspace
from loreforge_api.identity.tokens import hash_token, new_token
from loreforge_api.publication.service import remove_member_from_audiences

__all__ = ["resolve_campaign_access"]  # re-exported for callers of this module

INVITATION_INVALID = ApiError(
    400, "invitation_invalid", "This invitation is invalid or has expired."
)


def _clean_name(name: str, max_length: int = 200) -> str:
    cleaned = name.strip()
    if not 1 <= len(cleaned) <= max_length:
        raise ApiError(422, "validation_error", "The name must be 1-200 characters.")
    return cleaned


# --- campaigns ----------------------------------------------------------------------------


@dataclass(frozen=True)
class CampaignListItem:
    id: uuid.UUID
    name: str
    role: CampaignRole


def list_campaigns(db: Session, actor: uuid.UUID) -> list[CampaignListItem]:
    owned = db.scalars(
        select(Campaign)
        .join(Workspace, Workspace.id == Campaign.workspace_id)
        .where(Workspace.owner_account_id == actor)
    ).all()
    joined = db.scalars(
        select(Campaign)
        .join(Membership, Membership.campaign_id == Campaign.id)
        .where(Membership.account_id == actor, Membership.status == "active")
    ).all()
    items = [CampaignListItem(c.id, c.name, CampaignRole.GM) for c in owned]
    items += [CampaignListItem(c.id, c.name, CampaignRole.PLAYER) for c in joined]
    return sorted(items, key=lambda i: (i.name.lower(), i.id))


def create_campaign(
    db: Session, actor: uuid.UUID, *, name: str, gm_notes: str, request_id: str | None
) -> Campaign:
    workspace = db.scalars(
        select(Workspace).where(Workspace.owner_account_id == actor).order_by(Workspace.created_at)
    ).first()
    if workspace is None:
        raise FORBIDDEN
    campaign = Campaign(workspace_id=workspace.id, name=_clean_name(name), gm_notes=gm_notes)
    db.add(campaign)
    db.flush()
    audit.record(
        db,
        "campaign.created",
        actor_account_id=actor,
        request_id=request_id,
        workspace_id=workspace.id,
        campaign_id=campaign.id,
        target_type="campaign",
        target_id=campaign.id,
    )
    return campaign


# --- invitations ----------------------------------------------------------------------------


def create_invitation(
    db: Session,
    settings: Settings,
    access: CampaignAccess,
    actor: uuid.UUID,
    expires_in_hours: int | None,
    *,
    request_id: str | None,
) -> tuple[Invitation, str]:
    """Creates a single-use invitation. The raw token is returned once and never stored."""
    authorize(access, CampaignAction.MANAGE_INVITATIONS)
    hours = expires_in_hours or settings.invitation_default_hours
    if not 1 <= hours <= settings.invitation_max_hours:
        raise ApiError(422, "validation_error", "The invitation lifetime is out of range.")
    token = new_token()
    invitation = Invitation(
        campaign_id=access.campaign.id,
        token_hash=hash_token(token),
        created_by=actor,
        expires_at=datetime.now(UTC) + timedelta(hours=hours),
    )
    db.add(invitation)
    db.flush()
    audit.record(
        db,
        "invitation.created",
        actor_account_id=actor,
        request_id=request_id,
        workspace_id=access.campaign.workspace_id,
        campaign_id=access.campaign.id,
        target_type="invitation",
        target_id=invitation.id,
    )
    return invitation, token


InvitationStatus = Literal["pending", "redeemed", "revoked", "expired"]


@dataclass(frozen=True)
class InvitationItem:
    id: uuid.UUID
    created_at: datetime
    expires_at: datetime
    status: InvitationStatus


def _invitation_status(invitation: Invitation, now: datetime) -> InvitationStatus:
    if invitation.revoked_at is not None:
        return "revoked"
    if invitation.redeemed_at is not None:
        return "redeemed"
    if invitation.expires_at <= now:
        return "expired"
    return "pending"


def _invitation_item(invitation: Invitation, now: datetime) -> InvitationItem:
    return InvitationItem(
        invitation.id,
        invitation.created_at,
        invitation.expires_at,
        _invitation_status(invitation, now),
    )


def list_invitations(db: Session, access: CampaignAccess) -> list[InvitationItem]:
    authorize(access, CampaignAction.MANAGE_INVITATIONS)
    now = datetime.now(UTC)
    rows = db.scalars(
        select(Invitation)
        .where(Invitation.campaign_id == access.campaign.id)
        .order_by(Invitation.created_at, Invitation.id)
    ).all()
    return [_invitation_item(i, now) for i in rows]


def revoke_invitation(
    db: Session,
    access: CampaignAccess,
    actor: uuid.UUID,
    invitation_id: uuid.UUID,
    *,
    request_id: str | None,
) -> InvitationItem:
    """Revokes a not-yet-redeemed invitation. Idempotent; redeemed ones stay redeemed."""
    authorize(access, CampaignAction.MANAGE_INVITATIONS)
    invitation = db.scalars(
        select(Invitation)
        .where(Invitation.id == invitation_id, Invitation.campaign_id == access.campaign.id)
        .with_for_update()
    ).one_or_none()
    if invitation is None:
        raise NOT_FOUND
    now = datetime.now(UTC)
    if invitation.revoked_at is None and invitation.redeemed_at is None:
        invitation.revoked_at = now
        audit.record(
            db,
            "invitation.revoked",
            actor_account_id=actor,
            request_id=request_id,
            workspace_id=access.campaign.workspace_id,
            campaign_id=access.campaign.id,
            target_type="invitation",
            target_id=invitation.id,
        )
        db.flush()
    return _invitation_item(invitation, now)


def get_invitation_item(
    db: Session, access: CampaignAccess, invitation_id: uuid.UUID
) -> InvitationItem:
    authorize(access, CampaignAction.MANAGE_INVITATIONS)
    invitation = db.scalars(
        select(Invitation).where(
            Invitation.id == invitation_id, Invitation.campaign_id == access.campaign.id
        )
    ).one_or_none()
    if invitation is None:
        raise NOT_FOUND
    return _invitation_item(invitation, datetime.now(UTC))


@dataclass(frozen=True)
class ClaimedInvitation:
    id: uuid.UUID
    campaign_id: uuid.UUID


def claim_invitation(db: Session, token: str) -> ClaimedInvitation:
    """Atomically marks a valid invitation redeemed (single use under concurrency).

    The claim becomes durable only when the caller commits; any later failure in
    the same transaction rolls it back, leaving the invitation usable.
    """
    if len(token) > 128:
        raise INVITATION_INVALID
    now = datetime.now(UTC)
    row = db.execute(
        update(Invitation)
        .where(
            Invitation.token_hash == hash_token(token),
            Invitation.redeemed_at.is_(None),
            Invitation.revoked_at.is_(None),
            Invitation.expires_at > now,
        )
        .values(redeemed_at=now)
        .returning(Invitation.id, Invitation.campaign_id)
    ).one_or_none()
    if row is None:
        raise INVITATION_INVALID
    return ClaimedInvitation(row.id, row.campaign_id)


def join_campaign(
    db: Session, claimed: ClaimedInvitation, account_id: uuid.UUID, *, request_id: str | None
) -> Membership:
    campaign = db.scalars(select(Campaign).where(Campaign.id == claimed.campaign_id)).one()
    owner_id = db.scalar(
        select(Workspace.owner_account_id).where(Workspace.id == campaign.workspace_id)
    )
    if owner_id == account_id:
        raise ApiError(409, "cannot_join_own_campaign", "The GM cannot join as a player.")
    db.execute(update(Invitation).where(Invitation.id == claimed.id).values(redeemed_by=account_id))
    membership = db.scalars(
        select(Membership)
        .where(Membership.campaign_id == campaign.id, Membership.account_id == account_id)
        .with_for_update()
    ).one_or_none()
    if membership is not None and membership.status == "active":
        raise ApiError(409, "already_member", "You are already a member of this campaign.")
    if membership is not None:
        # A removed player must not let themselves back in with any spare link; only the GM
        # can reinstate them. The caller's rollback leaves the invitation unconsumed.
        raise ApiError(
            403,
            "membership_revoked",
            "Your access to this campaign was removed. Ask the GM to reinstate you.",
        )
    membership = Membership(campaign_id=campaign.id, account_id=account_id)
    db.add(membership)
    try:
        with db.begin_nested():
            db.flush()
    except IntegrityError as exc:  # concurrent join of the same account
        raise ApiError(409, "already_member", "You are already a member of this campaign.") from exc
    for event, target_type, target_id in (
        ("invitation.redeemed", "invitation", claimed.id),
        ("membership.created", "membership", membership.id),
    ):
        audit.record(
            db,
            event,
            actor_account_id=account_id,
            request_id=request_id,
            workspace_id=campaign.workspace_id,
            campaign_id=campaign.id,
            target_type=target_type,
            target_id=target_id,
        )
    return membership


def redeem_invitation(
    db: Session, token: str, account_id: uuid.UUID, *, request_id: str | None
) -> Membership:
    return join_campaign(db, claim_invitation(db, token), account_id, request_id=request_id)


# --- memberships ----------------------------------------------------------------------------


@dataclass(frozen=True)
class MemberItem:
    membership_id: uuid.UUID
    account_id: uuid.UUID
    display_name: str
    status: str


def list_members(db: Session, access: CampaignAccess) -> list[MemberItem]:
    authorize(access, CampaignAction.MANAGE_MEMBERS)
    rows = db.execute(
        select(Membership, Account.display_name)
        .join(Account, Account.id == Membership.account_id)
        .where(Membership.campaign_id == access.campaign.id)
        .order_by(Membership.created_at, Membership.id)
    ).all()
    return [MemberItem(m.id, m.account_id, name, m.status) for m, name in rows]


def get_member(db: Session, access: CampaignAccess, membership_id: uuid.UUID) -> MemberItem:
    authorize(access, CampaignAction.MANAGE_MEMBERS)
    row = db.execute(
        select(Membership, Account.display_name)
        .join(Account, Account.id == Membership.account_id)
        .where(Membership.id == membership_id, Membership.campaign_id == access.campaign.id)
    ).one_or_none()
    if row is None:
        raise NOT_FOUND
    membership, name = row
    return MemberItem(membership.id, membership.account_id, name, membership.status)


def revoke_membership(
    db: Session,
    access: CampaignAccess,
    actor: uuid.UUID,
    membership_id: uuid.UUID,
    *,
    request_id: str | None,
) -> MemberItem:
    """Revokes a membership and its character assignments. Idempotent."""
    authorize(access, CampaignAction.MANAGE_MEMBERS)
    membership = db.scalars(
        select(Membership)
        .where(Membership.id == membership_id, Membership.campaign_id == access.campaign.id)
        .with_for_update()
    ).one_or_none()
    if membership is None:
        raise NOT_FOUND
    if membership.status != "revoked":
        now = datetime.now(UTC)
        membership.status = "revoked"
        membership.revoked_at = now
        membership.revision += 1
        db.execute(
            update(CharacterAssignment)
            .where(
                CharacterAssignment.campaign_id == access.campaign.id,
                CharacterAssignment.account_id == membership.account_id,
                CharacterAssignment.status == "active",
            )
            .values(status="revoked", revoked_at=now)
        )
        remove_member_from_audiences(db, access, actor, membership.id, request_id=request_id)
        audit.record(
            db,
            "membership.revoked",
            actor_account_id=actor,
            request_id=request_id,
            workspace_id=access.campaign.workspace_id,
            campaign_id=access.campaign.id,
            target_type="membership",
            target_id=membership.id,
        )
        db.flush()
    name = db.scalar(select(Account.display_name).where(Account.id == membership.account_id))
    return MemberItem(membership.id, membership.account_id, name or "", membership.status)


def reinstate_membership(
    db: Session,
    access: CampaignAccess,
    actor: uuid.UUID,
    membership_id: uuid.UUID,
    *,
    request_id: str | None,
) -> MemberItem:
    """GM-only way back in for a revoked player. Old assignments stay revoked. Idempotent."""
    authorize(access, CampaignAction.MANAGE_MEMBERS)
    membership = db.scalars(
        select(Membership)
        .where(Membership.id == membership_id, Membership.campaign_id == access.campaign.id)
        .with_for_update()
    ).one_or_none()
    if membership is None:
        raise NOT_FOUND
    if membership.status != "active":
        membership.status = "active"
        membership.revoked_at = None
        membership.revision += 1
        audit.record(
            db,
            "membership.reinstated",
            actor_account_id=actor,
            request_id=request_id,
            workspace_id=access.campaign.workspace_id,
            campaign_id=access.campaign.id,
            target_type="membership",
            target_id=membership.id,
        )
        db.flush()
    name = db.scalar(select(Account.display_name).where(Account.id == membership.account_id))
    return MemberItem(membership.id, membership.account_id, name or "", membership.status)


# --- characters (spike) ---------------------------------------------------------------------


@dataclass(frozen=True)
class CharacterItem:
    id: uuid.UUID
    name: str
    gm_notes: str
    assigned_account_ids: list[uuid.UUID]


def create_character(
    db: Session,
    access: CampaignAccess,
    actor: uuid.UUID,
    *,
    name: str,
    gm_notes: str,
    request_id: str | None,
) -> PlayerCharacter:
    authorize(access, CampaignAction.MANAGE_CHARACTERS)
    character = PlayerCharacter(
        campaign_id=access.campaign.id, name=_clean_name(name), gm_notes=gm_notes
    )
    db.add(character)
    db.flush()
    audit.record(
        db,
        "character.created",
        actor_account_id=actor,
        request_id=request_id,
        workspace_id=access.campaign.workspace_id,
        campaign_id=access.campaign.id,
        target_type="player_character",
        target_id=character.id,
    )
    return character


def assign_character(
    db: Session,
    access: CampaignAccess,
    actor: uuid.UUID,
    character_id: uuid.UUID,
    account_id: uuid.UUID,
    *,
    request_id: str | None,
) -> CharacterAssignment:
    authorize(access, CampaignAction.MANAGE_CHARACTERS)
    character = db.scalars(
        select(PlayerCharacter).where(
            PlayerCharacter.id == character_id, PlayerCharacter.campaign_id == access.campaign.id
        )
    ).one_or_none()
    if character is None:
        raise NOT_FOUND
    active_member = db.scalar(
        select(Membership.id)
        .where(
            Membership.campaign_id == access.campaign.id,
            Membership.account_id == account_id,
            Membership.status == "active",
        )
        .with_for_update()
    )
    if active_member is None:
        raise ApiError(
            409, "not_an_active_member", "The account is not an active member of this campaign."
        )
    assignment = CharacterAssignment(
        campaign_id=access.campaign.id, character_id=character.id, account_id=account_id
    )
    db.add(assignment)
    try:
        with db.begin_nested():
            db.flush()
    except IntegrityError as exc:
        raise ApiError(
            409, "already_assigned", "The character is already assigned to this account."
        ) from exc
    audit.record(
        db,
        "character.assigned",
        actor_account_id=actor,
        request_id=request_id,
        workspace_id=access.campaign.workspace_id,
        campaign_id=access.campaign.id,
        target_type="character_assignment",
        target_id=assignment.id,
        details={"character_id": str(character.id), "account_id": str(account_id)},
    )
    return assignment


def _assignees(db: Session, character_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[uuid.UUID]]:
    result: dict[uuid.UUID, list[uuid.UUID]] = {cid: [] for cid in character_ids}
    rows = db.execute(
        select(CharacterAssignment.character_id, CharacterAssignment.account_id)
        .where(
            CharacterAssignment.character_id.in_(character_ids),
            CharacterAssignment.status == "active",
        )
        .order_by(CharacterAssignment.created_at)
    ).all()
    for character_id, account_id in rows:
        result[character_id].append(account_id)
    return result


def get_assignment(
    db: Session, access: CampaignAccess, assignment_id: uuid.UUID
) -> CharacterAssignment:
    authorize(access, CampaignAction.MANAGE_CHARACTERS)
    assignment = db.scalars(
        select(CharacterAssignment).where(
            CharacterAssignment.id == assignment_id,
            CharacterAssignment.campaign_id == access.campaign.id,
        )
    ).one_or_none()
    if assignment is None:
        raise NOT_FOUND
    return assignment


def list_characters(db: Session, access: CampaignAccess, actor: uuid.UUID) -> list[CharacterItem]:
    """GM: all characters. Player: only characters actively assigned to them."""
    query = select(PlayerCharacter).where(PlayerCharacter.campaign_id == access.campaign.id)
    if access.role is CampaignRole.PLAYER:
        authorize(access, CampaignAction.VIEW_OWN_CHARACTERS)
        query = query.join(
            CharacterAssignment, CharacterAssignment.character_id == PlayerCharacter.id
        ).where(CharacterAssignment.account_id == actor, CharacterAssignment.status == "active")
    characters = db.scalars(query.order_by(PlayerCharacter.name, PlayerCharacter.id)).all()
    assignees = _assignees(db, [c.id for c in characters])
    return [CharacterItem(c.id, c.name, c.gm_notes, assignees[c.id]) for c in characters]


def get_character(
    db: Session, access: CampaignAccess, actor: uuid.UUID, character_id: uuid.UUID
) -> CharacterItem:
    for item in list_characters(db, access, actor):
        if item.id == character_id:
            return item
    raise NOT_FOUND
