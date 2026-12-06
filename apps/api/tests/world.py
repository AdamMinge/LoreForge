"""Synthetic campaign fixture (docs/10-acceptance.md), built through domain services.

Workspace W1 (owner GM): campaign A (Alice, Bob), campaign B (Carol).
Workspace W2 (owner GM2): campaign Z. Oscar: authenticated outsider.
Every GM-private text contains the marker ``SECRET``.
"""

import uuid
from dataclasses import dataclass

from sqlalchemy.orm import Session

from loreforge_api.campaigns import service as campaigns
from loreforge_api.config import Settings
from loreforge_api.identity.models import Workspace
from loreforge_api.identity.passwords import PasswordService
from loreforge_api.identity.service import bootstrap_owner, create_account
from tests.helpers import PASSWORD

SECRET_MARKER = "SECRET"


@dataclass(frozen=True)
class World:
    gm: uuid.UUID
    gm2: uuid.UUID
    alice: uuid.UUID
    bob: uuid.UUID
    carol: uuid.UUID
    oscar: uuid.UUID
    campaign_a: uuid.UUID
    campaign_b: uuid.UUID
    campaign_z: uuid.UUID
    membership_alice: uuid.UUID
    membership_bob: uuid.UUID
    membership_carol: uuid.UUID
    pc_alice: uuid.UUID
    pc_bob: uuid.UUID
    pc_carol: uuid.UUID
    pc_z: uuid.UUID
    npc_a: uuid.UUID  # character in A assigned to nobody

    @staticmethod
    def email(name: str) -> str:
        return f"{name}@example.test"


def _account(db: Session, passwords: PasswordService, name: str) -> uuid.UUID:
    return create_account(
        db, passwords, email=World.email(name), password=PASSWORD, display_name=name.title()
    ).id


def _join(
    db: Session, settings: Settings, gm: uuid.UUID, campaign_id: uuid.UUID, account: uuid.UUID
) -> uuid.UUID:
    access = campaigns.resolve_campaign_access(db, gm, campaign_id)
    _, token = campaigns.create_invitation(db, settings, access, gm, None, request_id=None)
    membership = campaigns.redeem_invitation(db, token, account, request_id=None)
    return membership.id


def _character(
    db: Session, gm: uuid.UUID, campaign_id: uuid.UUID, name: str, assignee: uuid.UUID | None
) -> uuid.UUID:
    access = campaigns.resolve_campaign_access(db, gm, campaign_id)
    character = campaigns.create_character(
        db, access, gm, name=name, gm_notes=f"{SECRET_MARKER}-GM-NOTE {name}", request_id=None
    )
    if assignee is not None:
        campaigns.assign_character(db, access, gm, character.id, assignee, request_id=None)
    return character.id


def build_world(db: Session, settings: Settings, passwords: PasswordService) -> World:
    gm_workspace = bootstrap_owner(
        db,
        passwords,
        email=World.email("gm"),
        password=PASSWORD,
        display_name="GM",
        workspace_name="W1",
    )
    gm = gm_workspace.owner_account_id
    gm2 = _account(db, passwords, "gm2")
    db.add(Workspace(name="W2", owner_account_id=gm2))
    db.flush()
    alice, bob, carol, oscar = (
        _account(db, passwords, n) for n in ("alice", "bob", "carol", "oscar")
    )

    def campaign(owner: uuid.UUID, name: str) -> uuid.UUID:
        return campaigns.create_campaign(
            db, owner, name=name, gm_notes=f"{SECRET_MARKER}-CAMPAIGN-NOTE {name}", request_id=None
        ).id

    campaign_a, campaign_b = campaign(gm, "Campaign A"), campaign(gm, "Campaign B")
    campaign_z = campaign(gm2, "Campaign Z")
    m_alice = _join(db, settings, gm, campaign_a, alice)
    m_bob = _join(db, settings, gm, campaign_a, bob)
    m_carol = _join(db, settings, gm, campaign_b, carol)
    return World(
        gm=gm,
        gm2=gm2,
        alice=alice,
        bob=bob,
        carol=carol,
        oscar=oscar,
        campaign_a=campaign_a,
        campaign_b=campaign_b,
        campaign_z=campaign_z,
        membership_alice=m_alice,
        membership_bob=m_bob,
        membership_carol=m_carol,
        pc_alice=_character(db, gm, campaign_a, "PC-Alice", alice),
        pc_bob=_character(db, gm, campaign_a, "PC-Bob", bob),
        pc_carol=_character(db, gm, campaign_b, "PC-Carol", carol),
        pc_z=_character(db, gm2, campaign_z, "PC-Z", None),
        npc_a=_character(db, gm, campaign_a, "Unassigned-A", None),
    )
