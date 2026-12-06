import pytest
from pydantic import ValidationError

from loreforge_api.config import Settings


def test_settings_require_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LOREFORGE_DATABASE_URL", raising=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_settings_read_database_url_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOREFORGE_DATABASE_URL", "postgresql+psycopg://u:pw@db:5432/x")
    settings = Settings(_env_file=None)
    assert settings.database_url.get_secret_value() == "postgresql+psycopg://u:pw@db:5432/x"
    assert settings.environment == "development"


def test_settings_repr_hides_database_url() -> None:
    settings = Settings(database_url="postgresql+psycopg://u:hunter2@db:5432/x")
    assert "hunter2" not in repr(settings)
    assert "hunter2" not in str(settings.model_dump())


def test_settings_reject_unknown_environment() -> None:
    with pytest.raises(ValidationError):
        Settings(database_url="postgresql+psycopg://u:p@db/x", environment="staging")


@pytest.mark.parametrize(
    "overrides",
    [
        {"cookie_secure": False, "allowed_origins": ["https://lf.example"]},
        {"password_hash_profile": "test_fast", "allowed_origins": ["https://lf.example"]},
        {"allowed_origins": []},
    ],
)
def test_production_refuses_unsafe_settings(overrides: dict[str, object]) -> None:
    base: dict[str, object] = {
        "database_url": "postgresql+psycopg://u:p@db/x",
        "environment": "production",
    }
    with pytest.raises(ValidationError):
        Settings.model_validate(base | overrides)
