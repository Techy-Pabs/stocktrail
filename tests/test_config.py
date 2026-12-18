import logging
import string

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.config import Settings, database_warnings, settings

SECRET = "s" * 40


@pytest.mark.parametrize(
    "given, expected",
    [
        ("postgresql://u:pw@host/db?sslmode=require", "postgresql+psycopg://u:pw@host/db?sslmode=require"),
        ("postgres://u:pw@host:5432/db", "postgresql+psycopg://u:pw@host:5432/db"),
        ("postgresql+psycopg://u:pw@db:5432/db", "postgresql+psycopg://u:pw@db:5432/db"),
    ],
)
def test_database_url_uses_psycopg_driver(given, expected):
    assert Settings(_env_file=None, database_url=given, jwt_secret_key=SECRET).database_url == expected


def test_empty_database_url_is_rejected_clearly():
    with pytest.raises(ValidationError, match="DATABASE_URL is empty"):
        Settings(_env_file=None, database_url="  ", jwt_secret_key=SECRET)


def test_short_jwt_secret_is_rejected_without_showing_it():
    secret = "change-me"

    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None, database_url="postgresql://u:p@h/db", jwt_secret_key=secret)

    message = str(error.value)
    assert "jwt_secret_key" in message  # the error still names the setting
    assert secret not in message
    assert "input_value" not in message


def test_pharmacy_timezone_defaults_to_lagos_and_must_be_a_real_zone(monkeypatch):
    monkeypatch.delenv("PHARMACY_TIMEZONE", raising=False)
    base = {"_env_file": None, "database_url": "postgresql://u:p@h/db", "jwt_secret_key": SECRET}

    assert Settings(**base).pharmacy_zone.key == "Africa/Lagos"
    for bad in ("Lagos", "Mars/Olympus", "../etc/passwd"):
        with pytest.raises(ValidationError, match="PHARMACY_TIMEZONE must be an IANA time zone name"):
            Settings(**base, pharmacy_timezone=bad)


# --- Production settings --------------------------------------------------------

# 34 different characters: passes every check (built, not written out, so the
# secret scanner doesn't mistake a test value for a real key)
STRONG_SECRET = string.ascii_letters[:22] + string.digits + "-_"
NEON_STYLE_URL = "postgresql://u:pw@ep-example-123456.eu-central-1.aws.neon.tech/neondb?sslmode=require"


@pytest.fixture
def production(monkeypatch):
    """Settings(...) as production would build them, ignoring .env and the environment."""
    for name in ("ENVIRONMENT", "DATABASE_URL", "JWT_SECRET_KEY", "DEMO_ACCOUNT_EMAILS"):
        monkeypatch.delenv(name, raising=False)

    def _settings(database_url=NEON_STYLE_URL, jwt_secret_key=STRONG_SECRET, **extra):
        return Settings(
            _env_file=None, environment="production", database_url=database_url, jwt_secret_key=jwt_secret_key, **extra
        )

    return _settings


def test_environment_defaults_to_development(monkeypatch):
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    settings = Settings(_env_file=None, database_url="postgresql://u:p@h/db", jwt_secret_key=SECRET)
    assert settings.environment == "development"
    assert not settings.is_production


def test_environment_must_be_development_or_production():
    with pytest.raises(ValidationError, match="environment"):
        Settings(_env_file=None, environment="staging", database_url="postgresql://u:p@h/db", jwt_secret_key=SECRET)


def test_production_accepts_a_strong_secret_and_an_encrypted_connection(production):
    settings = production()
    assert settings.is_production
    for mode in ("require", "verify-ca", "verify-full"):
        production(database_url=f"postgresql://u:pw@host/db?sslmode={mode}&channel_binding=require")


@pytest.mark.parametrize(
    "secret",
    [
        "replace-with-the-output-of-the-command-above",  # the one in .env.example
        "change-me-change-me-change-me-change-me",
        "CHANGEME-please-0123456789-abcdefghij",
        "this-is-a-placeholder-secret-for-now-123",
        "example-jwt-secret-0123456789-abcdefghij",
        "your-secret-key-goes-here-0123456789abc",
        "s" * 40,  # long, but nothing like random
        "abababababababababababababababababab",
    ],
)
def test_production_refuses_a_placeholder_secret_without_showing_it(production, secret):
    with pytest.raises(ValidationError, match="JWT_SECRET_KEY looks like a placeholder") as error:
        production(jwt_secret_key=secret)
    assert secret not in str(error.value)


def test_production_refuses_a_secret_shorter_than_32_characters(production):
    secret = STRONG_SECRET[:31]
    with pytest.raises(ValidationError, match="jwt_secret_key") as error:
        production(jwt_secret_key=secret)
    assert secret not in str(error.value)


@pytest.mark.parametrize(
    "database_url",
    [
        "postgresql://u:pw@ep-example-123456.aws.neon.tech/neondb",  # no sslmode at all
        "postgresql://u:pw@ep-example-123456.aws.neon.tech/neondb?sslmode=disable",
        "postgresql://u:pw@ep-example-123456.aws.neon.tech/neondb?sslmode=prefer",  # may fall back to plain text
        "postgresql://u:pw@ep-example-123456.aws.neon.tech/neondb?sslmode=allow",
        "postgresql://u:pw@ep-example-123456.aws.neon.tech/neondb?channel_binding=require",
    ],
)
def test_production_requires_sslmode_require_without_showing_the_url(production, database_url):
    with pytest.raises(ValidationError, match="DATABASE_URL must end with \\?sslmode=require") as error:
        production(database_url=database_url)
    assert "pw@" not in str(error.value)


def test_development_allows_what_production_refuses(monkeypatch):
    monkeypatch.delenv("ENVIRONMENT", raising=False)
    Settings(
        _env_file=None,
        database_url="postgresql://u:p@db:5432/db",
        jwt_secret_key="replace-with-the-output-of-the-command-above",
    )


def test_a_pooled_neon_connection_string_gives_a_startup_warning(production):
    pooled = production(database_url=NEON_STYLE_URL.replace("ep-example-123456", "ep-example-123456-pooler"))
    [warning] = database_warnings(pooled)
    assert "-pooler" in warning and "DIRECT" in warning
    assert "pw" not in warning  # never the password


def test_the_direct_connection_string_gives_no_warning(production):
    assert database_warnings(production()) == []


def test_the_pooler_warning_is_logged_at_startup(monkeypatch, caplog):
    from app.main import app

    monkeypatch.setattr(settings, "database_url", NEON_STYLE_URL.replace(".eu-central-1", "-pooler.eu-central-1"))
    caplog.set_level(logging.WARNING, logger="app")
    with TestClient(app):  # entering runs the app's startup
        pass
    assert any("-pooler" in record.getMessage() for record in caplog.records if record.levelno == logging.WARNING)


def test_demo_account_emails_are_a_lowercase_set(monkeypatch):
    monkeypatch.delenv("DEMO_ACCOUNT_EMAILS", raising=False)
    base = {"_env_file": None, "database_url": "postgresql://u:p@h/db", "jwt_secret_key": SECRET}

    assert Settings(**base).demo_emails == frozenset()
    parsed = Settings(**base, demo_account_emails=" Owner@Demo.example , staff@demo.example,, ")
    assert parsed.demo_emails == {"owner@demo.example", "staff@demo.example"}
