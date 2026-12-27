from typing import Literal, Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

# A JWT secret containing any of these was copied from an example, not generated
PLACEHOLDER_HINTS = ("replace", "change", "placeholder", "example", "your-", "secret-key")
# sslmode values that encrypt the connection: require, or stricter
SECURE_SSL_MODES = ("require", "verify-ca", "verify-full")


class Settings(BaseSettings):
    # Read from environment variables first, then from a .env file if present.
    # extra="ignore" skips variables we don't use here (e.g. POSTGRES_PASSWORD).
    # hide_input_in_errors keeps values (which include secrets) out of the
    # error message when a setting is missing or invalid.
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    # "production" turns on the startup checks below and JSON logs
    environment: Literal["development", "production"] = "development"

    database_url: str
    # At least 32 characters, so a short or forgotten placeholder secret
    # stops the app at startup instead of signing guessable tokens
    jwt_secret_key: str = Field(min_length=32)
    jwt_expire_minutes: int = Field(30, ge=1)

    # Where the pharmacies are: decides what "today" is, for example when
    # checking that received stock hasn't already expired. An IANA name.
    pharmacy_timezone: str = "Africa/Lagos"

    # Comma separated. These accounts are shared by everyone trying the live
    # demo, so nobody can change their password, role or active status (403)
    demo_account_emails: str = ""

    @field_validator("pharmacy_timezone")
    @classmethod
    def known_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError(
                f"PHARMACY_TIMEZONE must be an IANA time zone name such as Africa/Lagos, not {value!r}"
            ) from None
        return value

    @property
    def pharmacy_zone(self) -> ZoneInfo:
        return ZoneInfo(self.pharmacy_timezone)

    @property
    def demo_emails(self) -> frozenset[str]:
        """DEMO_ACCOUNT_EMAILS as a set, lowercase (emails are stored lowercase)."""
        return frozenset(email.strip().lower() for email in self.demo_account_emails.split(",") if email.strip())

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @model_validator(mode="after")
    def safe_in_production(self) -> Self:
        """Refuse to start in production with settings that are only fine on
        a laptop. The messages never include the values: they are secrets."""
        if not self.is_production:
            return self
        secret = self.jwt_secret_key.lower()
        # (Shorter than 32 characters is refused in every environment, above.)
        if any(hint in secret for hint in PLACEHOLDER_HINTS) or len(set(secret)) < 10:
            raise ValueError(
                "JWT_SECRET_KEY looks like a placeholder. In production, generate one with: "
                'python3 -c "import secrets; print(secrets.token_urlsafe(64))"'
            )
        if make_url(self.database_url).query.get("sslmode") not in SECURE_SSL_MODES:
            raise ValueError(
                "DATABASE_URL must end with ?sslmode=require in production, so the connection to the "
                "database is encrypted. Neon's connection strings include it: use the string unchanged."
            )
        return self

    @field_validator("database_url")
    @classmethod
    def use_psycopg_driver(cls, url: str) -> str:
        if not url.strip():
            # e.g. an empty shell variable passed with "-e DATABASE_URL"
            raise ValueError("DATABASE_URL is empty")
        # Hosts such as Neon give URLs starting with postgresql:// (or postgres://).
        # SQLAlchemy reads that as "use psycopg2", which isn't installed, so switch
        # it to psycopg (version 3). Options such as ?sslmode=require are kept.
        for prefix in ("postgresql://", "postgres://"):
            if url.startswith(prefix):
                return "postgresql+psycopg://" + url.removeprefix(prefix)
        return url


def database_warnings(settings: Settings) -> list[str]:
    """Problems worth a warning at startup, but not worth refusing to start."""
    host = make_url(settings.database_url).host or ""
    if "-pooler" in host:
        return [
            "DATABASE_URL points at Neon's connection pooler (the host contains -pooler). Use the DIRECT "
            "connection string: selling relies on each connection's READ COMMITTED isolation level, and a "
            "pooled connection is shared between sessions. See docs/DEPLOYMENT.md."
        ]
    return []


settings = Settings()
