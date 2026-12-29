from functools import lru_cache
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    APP_NAME: str = "SecureGen AI"
    ENVIRONMENT: str = "development"
    API_PREFIX: str = "/api"

    DATABASE_URL: str = Field(..., description="Runtime SQLAlchemy database connection string")
    DATABASE_MIGRATION_URL: str | None = Field(
        default=None, description="Privileged migration connection string used only by Alembic/setup"
    )
    REDIS_URL: str = "redis://redis:6379/0"
    CELERY_BROKER_URL: str = "redis://redis:6379/0"
    CELERY_RESULT_BACKEND: str = "redis://redis:6379/1"

    JWT_SECRET_KEY: str = Field(..., min_length=16, description="Signing key for JWT access tokens")
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRE_MINUTES: int = 60
    JWT_ISSUER: str = "securegen-ai"
    JWT_AUDIENCE: str = "securegen-api"
    ENABLE_OPENAPI_DOCS: bool = False

    INITIAL_USER_CREDITS: int = 50
    GENERATION_CREDIT_COST: int = 10
    SIM_MIN_SECONDS: int = 30
    SIM_MAX_SECONDS: int = 90
    JOB_MAX_RETRIES: int = 3
    STALE_JOB_TIMEOUT_SECONDS: int = 600
    ENABLE_TEST_FAILURE_SIMULATION: bool = False

    PROBE_USER_EMAIL: str | None = None
    PROBE_USER_PASSWORD: str | None = None
    PROBE_SIM_SECONDS: int = 1

    CORS_ORIGINS: list[str] = ["http://localhost:3000", "http://127.0.0.1:3000"]


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
