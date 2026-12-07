"""Database-level guarantees of the identity/campaign schema (migration 0002)."""

import uuid

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Engine, func, text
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
from loreforge_api.lore.models import LoreEntry, LoreRelation
from loreforge_api.migrations_runtime import alembic_config
from loreforge_api.publication.models import Publication, PublicationAudience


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


def test_relation_endpoints_must_share_the_campaign(db: Session) -> None:
    campaign_a, campaign_b = _campaign(db), _campaign(db)
    entry_a = LoreEntry(campaign_id=campaign_a.id, title="A")
    entry_b = LoreEntry(campaign_id=campaign_b.id, title="B")
    db.add_all([entry_a, entry_b])
    db.flush()
    db.add(
        LoreRelation(
            campaign_id=campaign_a.id, from_entry_id=entry_a.id, to_entry_id=entry_b.id, label="x"
        )
    )
    with pytest.raises(IntegrityError):
        db.flush()


def test_publication_audience_must_be_a_membership_of_the_same_campaign(db: Session) -> None:
    campaign_a, campaign_b = _campaign(db), _campaign(db)
    carol = _account(db, "carol")
    membership_b = Membership(campaign_id=campaign_b.id, account_id=carol.id)
    entry = LoreEntry(campaign_id=campaign_a.id, title="Handout")
    db.add_all([membership_b, entry])
    db.flush()
    publication = Publication(
        campaign_id=campaign_a.id,
        source_id=entry.id,
        source_revision=1,
        snapshot={"title": "Handout"},
        audience="selected",
        published_by=carol.id,
        published_at=func.now(),
    )
    db.add(publication)
    db.flush()
    db.add(
        PublicationAudience(
            publication_id=publication.id, membership_id=membership_b.id, campaign_id=campaign_a.id
        )
    )
    with pytest.raises(IntegrityError):
        db.flush()


def test_publication_source_must_belong_to_its_campaign(db: Session) -> None:
    campaign_a, campaign_b = _campaign(db), _campaign(db)
    gm = _account(db, "gm-x")
    entry_b = LoreEntry(campaign_id=campaign_b.id, title="Secret B")
    db.add(entry_b)
    db.flush()
    db.add(
        Publication(
            campaign_id=campaign_a.id,
            source_id=entry_b.id,
            source_revision=1,
            snapshot={},
            audience="all_players",
            published_by=gm.id,
            published_at=func.now(),
        )
    )
    with pytest.raises(IntegrityError):
        db.flush()


def test_search_vector_is_generated_from_search_text_only(db: Session) -> None:
    campaign = _campaign(db)
    gm = _account(db, "gm-y")
    entry = LoreEntry(campaign_id=campaign.id, title="T", gm_secret="dragon-hoard")
    db.add(entry)
    db.flush()
    db.add(
        Publication(
            campaign_id=campaign.id,
            source_id=entry.id,
            source_revision=1,
            snapshot={"title": "Harbour rumour"},
            search_text="Harbour rumour",
            audience="all_players",
            published_by=gm.id,
            published_at=func.now(),
        )
    )
    db.flush()
    match = text(
        "SELECT count(*) FROM publication WHERE search_vector @@ plainto_tsquery('simple', :q)"
    )
    assert db.execute(match, {"q": "harbour"}).scalar_one() == 1
    assert db.execute(match, {"q": "dragon"}).scalar_one() == 0


def test_transactions_left_idle_are_terminated(engine: Engine) -> None:
    """A stalled request cannot hold a pooled connection (and its locks) indefinitely."""
    with engine.connect() as conn:
        assert conn.execute(text("SHOW idle_in_transaction_session_timeout")).scalar() == "30s"


def test_lore_retrieval_vector_is_stored_folded_and_excludes_secrets(db: Session) -> None:
    """P0-06 review: AI retrieval reads an indexed generated vector, never the secret."""
    campaign = _campaign(db)
    db.add(
        LoreEntry(
            campaign_id=campaign.id,
            title="Wilcza Skała",
            summary="Klif",
            body="Zatoka",
            gm_secret="dragon-hoard",
        )
    )
    db.flush()
    match = text(
        "SELECT count(*) FROM lore_entry WHERE retrieval_vector @@ to_tsquery('simple', :q)"
    )
    assert db.execute(match, {"q": "skala"}).scalar_one() == 1  # folded and lowered
    assert db.execute(match, {"q": "zatok:*"}).scalar_one() == 1
    assert db.execute(match, {"q": "dragon:*"}).scalar_one() == 0
    indexes = db.execute(
        text("SELECT indexdef FROM pg_indexes WHERE tablename = 'lore_entry'")
    ).scalars()
    assert any("gin" in d and "retrieval_vector" in d for d in indexes)
