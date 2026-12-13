from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parents[4]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ROOT_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    postgres_db: str
    postgres_user: str
    postgres_password: SecretStr
    postgres_host: str = "127.0.0.1"
    postgres_port: int = 5432
    environment: Literal["development", "test", "production"] = "development"
    jwt_secret: SecretStr
    jwt_issuer: str = "wishlist-api"
    jwt_audience: str = "wishlist-clients"
    access_token_seconds: int = Field(default=900, ge=60, le=900)
    refresh_token_days: int = Field(default=30, ge=1, le=30)
    cors_origins: list[str] = ["http://localhost:3000"]
    email_delivery_enabled: bool = False
    email_payload_encryption_key: SecretStr | None = None
    smtp_host: str = ""
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_security: Literal["starttls", "tls", "none"] = "starttls"
    smtp_username: str = ""
    smtp_password: SecretStr | None = None
    email_from: str = ""
    web_base_url: str = "http://localhost:3000"
    verification_lifetime_seconds: int = Field(default=3600, ge=60, le=3600)
    verification_cooldown_seconds: int = Field(default=60, ge=1)
    verification_hourly_limit: int = Field(default=3, ge=1)
    registration_ip_hourly_limit: int = Field(default=5, ge=1)
    verification_resend_ip_hourly_limit: int = Field(default=5, ge=1)
    verification_confirm_ip_minute_limit: int = Field(default=10, ge=1)
    email_daily_send_budget: int = Field(default=250, ge=3)

    @model_validator(mode="after")
    def validate_security(self) -> "Settings":
        secret = self.jwt_secret.get_secret_value()
        if len(secret.encode()) < 32 or secret.startswith("replace_"):
            raise ValueError(
                "JWT_SECRET must be a randomly generated secret of 32+ bytes"
            )
        if not self.cors_origins:
            raise ValueError("At least one explicit browser origin is required")
        for origin in self.cors_origins:
            parsed = urlsplit(origin)
            if (
                parsed.scheme not in {"http", "https"}
                or not parsed.netloc
                or parsed.path
                or parsed.query
                or parsed.fragment
                or parsed.username
                or "*" in origin
            ):
                raise ValueError("CORS_ORIGINS must contain exact HTTP(S) origins")
            if self.environment == "production" and parsed.scheme != "https":
                raise ValueError("Production browser origins must use HTTPS")
        if self.email_delivery_enabled:
            if self.smtp_username and not self.smtp_password:
                raise ValueError("SMTP authentication requires SMTP_PASSWORD")
            from cryptography.fernet import Fernet
            from email_validator import validate_email

            if not self.email_payload_encryption_key or not self.smtp_host:
                raise ValueError(
                    "Enabled email requires an encryption key and SMTP host"
                )
            try:
                Fernet(self.email_payload_encryption_key.get_secret_value().encode())
                validate_email(self.email_from, check_deliverability=False)
            except (ValueError, TypeError):
                raise ValueError("Invalid email encryption key or sender") from None
            web = urlsplit(self.web_base_url)
            if (
                web.scheme not in {"http", "https"}
                or not web.netloc
                or web.path not in {"", "/"}
                or web.query
                or web.fragment
                or web.username
            ):
                raise ValueError("WEB_BASE_URL must be an HTTP(S) origin")
            if self.environment == "production" and (
                web.scheme != "https" or self.smtp_security == "none"
            ):
                raise ValueError("Production email requires HTTPS links and SMTP TLS")
        return self

    @property
    def secure_cookie(self) -> bool:
        return self.environment == "production"

    @property
    def cookie_name(self) -> str:
        return (
            "__Secure-wishlist_refresh"
            if self.secure_cookie
            else "wishlist_refresh_dev"
        )


settings = Settings()
