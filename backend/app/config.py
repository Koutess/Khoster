
"""
Khoster application configuration.

Loads settings from environment variables and an optional
local .env file. Sensitive settings are kept out of logs.
"""

from functools import lru_cache
from typing import Optional

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL


class Settings(BaseSettings):
    """Central configuration for the Khoster application."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        env_ignore_empty=True,
    )

    # Application
    app_name: str = "Khoster"
    app_env: str = "development"
    log_level: str = "INFO"

    # Public addresses
    public_site_url: str = "http://localhost:8080"
    api_public_url: str = "http://localhost:8000"

    # PostgreSQL
    db_host: str = "localhost"
    db_port: int = 5432
    db_name: str = "khoster"
    db_user: str = "khoster"
    db_password: SecretStr

    # Authentication
    jwt_secret: SecretStr = Field(min_length=32)
    jwt_access_token_expire_minutes: int = Field(
        default=30,
        ge=5,
        le=1440,
    )
    admin_bootstrap_token: SecretStr = Field(min_length=32)

    # Frontend security
    cors_origins: str = (
        "http://localhost:8080,http://localhost:5173"
    )

    # Storage provider
    storage_provider: str = "s3"

    s3_endpoint_url: str = "http://minio:9000"
    s3_public_endpoint_url: str = "http://localhost:9000"
    s3_region: str = "us-east-1"
    s3_bucket: str = "khoster"
    s3_access_key_id: str = "khoster-local"
    s3_secret_access_key: SecretStr

    # Email notifications
    resend_api_key: Optional[SecretStr] = None
    email_from: Optional[str] = None

    @property
    def database_url(self) -> URL:
        """Build a safely escaped PostgreSQL connection URL."""
        return URL.create(
            drivername="postgresql+psycopg",
            username=self.db_user,
            password=self.db_password.get_secret_value(),
            host=self.db_host,
            port=self.db_port,
            database=self.db_name,
        )

    @property
    def allowed_origins(self) -> list[str]:
        """Convert the comma-separated CORS setting into a list."""
        return [
            origin.strip().rstrip("/")
            for origin in self.cors_origins.split(",")
            if origin.strip()
        ]

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() == "production"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return one cached settings instance."""
    return Settings()


settings = get_settings()
