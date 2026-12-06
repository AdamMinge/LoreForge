"""Campaign, invitation, membership and (spike) character endpoints.

GM and player responses use distinct DTOs; player DTOs have no GM fields at all.
"""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from loreforge_api.campaigns import service
from loreforge_api.campaigns.models import Campaign
from loreforge_api.campaigns.policy import CampaignAccess, CampaignRole, resolve_campaign_access
from loreforge_api.errors import ApiError
from loreforge_api.identity.passwords import MAX_PASSWORD_LENGTH, PasswordService
from loreforge_api.identity.routes import (
    AccountView,
    limiters_of,
    passwords_of,
    set_session_cookie,
)
from loreforge_api.identity.service import (
    EmailAlreadyRegisteredError,
    InvalidAccountDataError,
    create_account,
    issue_session,
)
from loreforge_api.schemas import StrictRequest
from loreforge_api.security import (
    CurrentActor,
    DbSession,
    OptionalActor,
    client_ip,
    request_id,
    settings_of,
)

router = APIRouter(tags=["campaigns"])

MAX_NOTES = 20_000


# --- DTOs -----------------------------------------------------------------------------------


class CampaignSummary(BaseModel):
    id: uuid.UUID
    name: str
    role: CampaignRole


class GmCampaignView(BaseModel):
    role: Literal["gm"]
    id: uuid.UUID
    name: str
    gm_notes: str
    revision: int


class PlayerCampaignView(BaseModel):
    role: Literal["player"]
    id: uuid.UUID
    name: str


CampaignView = Annotated[GmCampaignView | PlayerCampaignView, Field(discriminator="role")]


class CreateCampaignRequest(StrictRequest):
    name: str = Field(min_length=1, max_length=200)
    gm_notes: str = Field(default="", max_length=MAX_NOTES)


class CreateInvitationRequest(StrictRequest):
    expires_in_hours: int | None = Field(default=None, ge=1, le=720)


class InvitationCreated(BaseModel):
    id: uuid.UUID
    campaign_id: uuid.UUID
    token: str = Field(description="Shown once; only its hash is stored.")
    expires_at: datetime


class InvitationView(BaseModel):
    """GM listing entry. The token is never retrievable after creation."""

    id: uuid.UUID
    created_at: datetime
    expires_at: datetime
    status: service.InvitationStatus


class NewAccountRequest(StrictRequest):
    email: str = Field(max_length=320)
    password: str = Field(max_length=MAX_PASSWORD_LENGTH + 1)
    display_name: str = Field(max_length=200)


class RedeemInvitationRequest(StrictRequest):
    token: str = Field(min_length=1, max_length=200)
    new_account: NewAccountRequest | None = None


class RedeemInvitationResponse(BaseModel):
    campaign: CampaignSummary
    account: AccountView
    csrf_token: str | None = Field(
        default=None, description="Present when a new account and session were created."
    )


class MemberView(BaseModel):
    membership_id: uuid.UUID
    account_id: uuid.UUID
    display_name: str
    status: Literal["active", "revoked"]


class CreateCharacterRequest(StrictRequest):
    name: str = Field(min_length=1, max_length=200)
    gm_notes: str = Field(default="", max_length=MAX_NOTES)


class AssignCharacterRequest(StrictRequest):
    account_id: uuid.UUID


class AssignmentView(BaseModel):
    id: uuid.UUID
    character_id: uuid.UUID
    account_id: uuid.UUID
    status: Literal["active", "revoked"]


class GmCharacterView(BaseModel):
    id: uuid.UUID
    name: str
    gm_notes: str
    assigned_account_ids: list[uuid.UUID]


class PlayerCharacterView(BaseModel):
    id: uuid.UUID
    name: str


CharacterView = GmCharacterView | PlayerCharacterView


def campaign_access(campaign_id: uuid.UUID, actor: CurrentActor, db: DbSession) -> CampaignAccess:
    return resolve_campaign_access(db, actor.account_id, campaign_id)


Access = Annotated[CampaignAccess, Depends(campaign_access)]


def _character_view(access: CampaignAccess, item: service.CharacterItem) -> CharacterView:
    if access.role is CampaignRole.GM:
        return GmCharacterView(
            id=item.id,
            name=item.name,
            gm_notes=item.gm_notes,
            assigned_account_ids=item.assigned_account_ids,
        )
    return PlayerCharacterView(id=item.id, name=item.name)


# --- campaigns ------------------------------------------------------------------------------


@router.get("/campaigns")
def list_campaigns(actor: CurrentActor, db: DbSession) -> list[CampaignSummary]:
    return [
        CampaignSummary(id=i.id, name=i.name, role=i.role)
        for i in service.list_campaigns(db, actor.account_id)
    ]


@router.post("/campaigns", status_code=201)
def create_campaign(
    body: CreateCampaignRequest, request: Request, actor: CurrentActor, db: DbSession
) -> GmCampaignView:
    campaign = service.create_campaign(
        db, actor.account_id, name=body.name, gm_notes=body.gm_notes, request_id=request_id(request)
    )
    db.commit()
    return GmCampaignView(
        role="gm",
        id=campaign.id,
        name=campaign.name,
        gm_notes=campaign.gm_notes,
        revision=campaign.revision,
    )


@router.get("/campaigns/{campaign_id}", response_model=CampaignView)
def get_campaign(access: Access) -> GmCampaignView | PlayerCampaignView:
    c = access.campaign
    if access.role is CampaignRole.GM:
        return GmCampaignView(
            role="gm", id=c.id, name=c.name, gm_notes=c.gm_notes, revision=c.revision
        )
    return PlayerCampaignView(role="player", id=c.id, name=c.name)


# --- invitations ----------------------------------------------------------------------------


@router.post("/campaigns/{campaign_id}/invitations", status_code=201)
def create_invitation(
    body: CreateInvitationRequest,
    request: Request,
    access: Access,
    actor: CurrentActor,
    db: DbSession,
) -> InvitationCreated:
    invitation, token = service.create_invitation(
        db,
        settings_of(request),
        access,
        actor.account_id,
        body.expires_in_hours,
        request_id=request_id(request),
    )
    db.commit()
    return InvitationCreated(
        id=invitation.id,
        campaign_id=invitation.campaign_id,
        token=token,
        expires_at=invitation.expires_at,
    )


def _invitation_view(item: service.InvitationItem) -> InvitationView:
    return InvitationView(
        id=item.id,
        created_at=item.created_at,
        expires_at=item.expires_at,
        status=item.status,
    )


@router.get("/campaigns/{campaign_id}/invitations")
def list_invitations(access: Access, db: DbSession) -> list[InvitationView]:
    return [_invitation_view(i) for i in service.list_invitations(db, access)]


@router.post("/campaigns/{campaign_id}/invitations/{invitation_id}/revoke")
def revoke_invitation(
    invitation_id: uuid.UUID,
    request: Request,
    access: Access,
    actor: CurrentActor,
    db: DbSession,
) -> InvitationView:
    item = service.revoke_invitation(
        db, access, actor.account_id, invitation_id, request_id=request_id(request)
    )
    db.commit()
    return _invitation_view(item)


@router.post("/invitations/redeem", status_code=201)
def redeem_invitation(
    body: RedeemInvitationRequest,
    request: Request,
    response: Response,
    actor: OptionalActor,
    db: DbSession,
    passwords: Annotated[PasswordService, Depends(passwords_of)],
) -> RedeemInvitationResponse:
    if not limiters_of(request)["redeem_ip"].acquire(client_ip(request)):
        raise ApiError(429, "rate_limited", "Too many attempts. Try again later.")

    if actor is not None and body.new_account is not None:
        raise ApiError(400, "bad_request", "Sign out before creating a new account.")
    if actor is None and body.new_account is None:
        raise ApiError(401, "unauthenticated", "Sign in or provide new account details.")

    rid = request_id(request)
    claimed = service.claim_invitation(db, body.token)  # validates before touching accounts
    if actor is not None:
        account_id, display_name = actor.account_id, actor.display_name
    else:
        new = body.new_account
        if new is None:  # pragma: no cover - excluded by the check above
            raise ApiError(401, "unauthenticated", "Authentication is required.")
        try:
            account = create_account(
                db,
                passwords,
                email=new.email,
                password=new.password,
                display_name=new.display_name,
            )
        except InvalidAccountDataError as exc:
            raise ApiError(
                422,
                "validation_error",
                "The request is invalid.",
                fields=[
                    {
                        "loc": ["body", "new_account", exc.field],
                        "type": "invalid",
                        "message": "Invalid value.",
                    }
                ],
            ) from exc
        except EmailAlreadyRegisteredError as exc:
            raise ApiError(
                409,
                "account_exists",
                "An account with this e-mail exists. Sign in, then open the invitation again.",
            ) from exc
        account_id, display_name = account.id, account.display_name

    membership = service.join_campaign(db, claimed, account_id, request_id=rid)
    issued = issue_session(db, settings_of(request), account_id) if actor is None else None
    campaign_name = db.scalars(
        select(Campaign.name).where(Campaign.id == membership.campaign_id)
    ).one()
    db.commit()
    if issued is not None:
        set_session_cookie(request, response, issued.token)
    return RedeemInvitationResponse(
        campaign=CampaignSummary(
            id=membership.campaign_id, name=campaign_name, role=CampaignRole.PLAYER
        ),
        account=AccountView(id=account_id, display_name=display_name),
        csrf_token=issued.csrf_token if issued is not None else None,
    )


# --- members --------------------------------------------------------------------------------


def _member_view(item: service.MemberItem) -> MemberView:
    return MemberView(
        membership_id=item.membership_id,
        account_id=item.account_id,
        display_name=item.display_name,
        status="revoked" if item.status == "revoked" else "active",
    )


@router.get("/campaigns/{campaign_id}/members")
def list_members(access: Access, db: DbSession) -> list[MemberView]:
    return [_member_view(m) for m in service.list_members(db, access)]


@router.post("/campaigns/{campaign_id}/members/{membership_id}/revoke")
def revoke_member(
    membership_id: uuid.UUID,
    request: Request,
    access: Access,
    actor: CurrentActor,
    db: DbSession,
) -> MemberView:
    item = service.revoke_membership(
        db, access, actor.account_id, membership_id, request_id=request_id(request)
    )
    db.commit()
    return _member_view(item)


@router.post("/campaigns/{campaign_id}/members/{membership_id}/reinstate")
def reinstate_member(
    membership_id: uuid.UUID,
    request: Request,
    access: Access,
    actor: CurrentActor,
    db: DbSession,
) -> MemberView:
    item = service.reinstate_membership(
        db, access, actor.account_id, membership_id, request_id=request_id(request)
    )
    db.commit()
    return _member_view(item)


# --- characters (spike) ---------------------------------------------------------------------


@router.post("/campaigns/{campaign_id}/characters", status_code=201)
def create_character(
    body: CreateCharacterRequest,
    request: Request,
    access: Access,
    actor: CurrentActor,
    db: DbSession,
) -> GmCharacterView:
    character = service.create_character(
        db,
        access,
        actor.account_id,
        name=body.name,
        gm_notes=body.gm_notes,
        request_id=request_id(request),
    )
    db.commit()
    return GmCharacterView(
        id=character.id, name=character.name, gm_notes=character.gm_notes, assigned_account_ids=[]
    )


@router.post("/campaigns/{campaign_id}/characters/{character_id}/assignments", status_code=201)
def assign_character(
    character_id: uuid.UUID,
    body: AssignCharacterRequest,
    request: Request,
    access: Access,
    actor: CurrentActor,
    db: DbSession,
) -> AssignmentView:
    assignment = service.assign_character(
        db, access, actor.account_id, character_id, body.account_id, request_id=request_id(request)
    )
    db.commit()
    return AssignmentView(
        id=assignment.id,
        character_id=assignment.character_id,
        account_id=assignment.account_id,
        status="active",
    )


@router.get("/campaigns/{campaign_id}/characters", response_model=list[CharacterView])
def list_characters(access: Access, actor: CurrentActor, db: DbSession) -> list[CharacterView]:
    return [
        _character_view(access, i) for i in service.list_characters(db, access, actor.account_id)
    ]


@router.get("/campaigns/{campaign_id}/characters/{character_id}", response_model=CharacterView)
def get_character(
    character_id: uuid.UUID, access: Access, actor: CurrentActor, db: DbSession
) -> CharacterView:
    return _character_view(
        access, service.get_character(db, access, actor.account_id, character_id)
    )
