"""Database-level guarantees of the identity/campaign schema (migration 0002)."""

import uuid

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from loreforge_api.audit import AuditEvent
from loreforge_api.campaigns.models import (
    Campaign,
    CharacterAssignment,
    Membership,
    PlayerCharacter,
)
from loreforge_api.db import Base
from loreforge_api.identity.models import Account, Workspace
from loreforge_api.migrations_runtime import alembic_config


def _account(db: Session, name: str) -> Account:
    account = Account(
        email=f"{name}@example.test",
        email_normalized=f"{name}@example.test",
        display_name=name,
        password_hash="not-a-real-hash",
    )
    db.add(account)
    db.flush()
    return account


def _campaign(db: Session) -> Campaign:
    owner = _account(db, f"gm-{uuid.uuid4().hex[:6]}")
    workspace = Workspace(name="W", owner_account_id=owner.id)
    db.add(workspace)
    db.flush()
    campaign = Campaign(workspace_id=workspace.id, name="A")
    db.add(campaign)
    db.flush()
    return campaign


def test_models_match_migrations(engine: Engine) -> None:
    with engine.connect() as conn:
        diffs = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diffs == []


def test_migration_round_trip_to_base(empty_database_url: str) -> None:
    config = alembic_config(empty_database_url)
    command.upgrade(config, "head")
    command.downgrade(config, "base")
    command.upgrade(config, "head")


def test_audit_event_is_append_only(db: Session) -> None:
    event = AuditEvent(action="test.created", details={"k": "v"})
    db.add(event)
    db.commit()
    with pytest.raises(DBAPIError, match="append-only"):
        db.execute(text("UPDATE audit_event SET action = 'tampered'"))
    db.rollback()
    with pytest.raises(DBAPIError, match="append-only"):
        db.execute(text("DELETE FROM audit_event"))
    db.rollback()
    with pytest.raises(DBAPIError, match="append-only"):
        db.execute(text("TRUNCATE audit_event"))
    db.rollback()
    assert db.execute(text("SELECT action FROM audit_event")).scalar_one() == "test.created"


def test_assignment_requires_same_campaign_membership(db: Session) -> None:
    campaign_a = _campaign(db)
    campaign_b = _campaign(db)
    alice = _account(db, "alice")
    db.add(Membership(campaign_id=campaign_a.id, account_id=alice.id))
    pc_b = PlayerCharacter(campaign_id=campaign_b.id, name="PC in B")
    db.add(pc_b)
    db.flush()
    # Character from campaign B assigned "in campaign A": rejected by composite FK.
    db.add(
        CharacterAssignment(campaign_id=campaign_a.id, character_id=pc_b.id, account_id=alice.id)
    )
    with pytest.raises(IntegrityError):
        db.flush()


def test_assignment_requires_membership(db: Session) -> None:
    campaign = _campaign(db)
    outsider = _account(db, "oscar")
    pc = PlayerCharacter(campaign_id=campaign.id, name="PC")
    db.add(pc)
    db.flush()
    db.add(CharacterAssignment(campaign_id=campaign.id, character_id=pc.id, account_id=outsider.id))
    with pytest.raises(IntegrityError):
        db.flush()


def test_one_active_assignment_per_character_and_account(db: Session) -> None:
    campaign = _campaign(db)
    alice = _account(db, "alice")
    db.add(Membership(campaign_id=campaign.id, account_id=alice.id))
    pc = PlayerCharacter(campaign_id=campaign.id, name="PC")
    db.add(pc)
    db.flush()
    db.add(CharacterAssignment(campaign_id=campaign.id, character_id=pc.id, account_id=alice.id))
    db.flush()
    db.add(CharacterAssignment(campaign_id=campaign.id, character_id=pc.id, account_id=alice.id))
    with pytest.raises(IntegrityError):
        db.flush()


def test_membership_status_is_constrained(db: Session) -> None:
    campaign = _campaign(db)
    alice = _account(db, "alice")
    db.add(Membership(campaign_id=campaign.id, account_id=alice.id, status="superuser"))
    with pytest.raises(IntegrityError):
        db.flush()


def test_account_email_is_unique_case_insensitively_via_normalized_column(db: Session) -> None:
    _account(db, "alice")
    db.add(
        Account(
            email="ALICE@example.test",
            email_normalized="alice@example.test",
            display_name="dup",
            password_hash="x",
        )
    )
    with pytest.raises(IntegrityError):
        db.flush()
