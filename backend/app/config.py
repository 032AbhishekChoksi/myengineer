"""Application configuration via pydantic-settings."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed application settings loaded from environment variables or `.env`."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_env: Literal["development", "test", "production"] = "development"
    app_version: str = "0.1.0"
    database_url: str = "sqlite+aiosqlite:///./data/myengineer.db"
    data_dir: Path = Path("./data")
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173"]
    )
    secret_key_file: Path = Path("./data/secret.key")
    fernet_secret_key: SecretStr | None = None
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    log_llm_payloads: bool = False

    # Optional fallback provider credentials from environment
    openai_api_key: SecretStr | None = None
    anthropic_api_key: SecretStr | None = None
    gemini_api_key: SecretStr | None = None
    ollama_base_url: str = "http://localhost:11434"

    # Phase 2: Sandbox & Agent Loop settings
    sandbox_backend: Literal["docker", "fake"] = "docker"
    sandbox_image: str = "myengineer-sandbox:latest"
    sandbox_idle_ttl_s: int = 1800
    sandbox_memory_limit: str = "512m"
    sandbox_cpu_quota: int = 100000  # 1.0 vCPU (100000 / 100000)
    sandbox_pids_limit: int = 128
    sandbox_default_timeout_s: int = 60
    sandbox_max_output_bytes: int = 1024 * 1024  # 1 MB
    sandbox_egress_proxy_url: str | None = None

    agent_max_steps: int = 40
    agent_max_consecutive_errors: int = 5
    agent_approval_timeout_s: int = 600
    agent_max_concurrent_tasks: int = 4
    event_coalesce_ms: int = 50

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: str) -> str:
        """Ensure DATABASE_URL is a non-empty valid connection string."""
        cleaned = value.strip()
        if not cleaned or "://" not in cleaned:
            raise ValueError(
                "DATABASE_URL must be a valid SQLAlchemy URL (e.g. sqlite+aiosqlite:///./data/myengineer.db)"
            )
        return cleaned

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, value: Any) -> list[str]:
        """Accept either a JSON array or a comma-separated string for CORS_ORIGINS."""
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        if isinstance(value, str):
            raw = value.strip()
            if not raw:
                return []
            if raw.startswith("["):
                parsed = json.loads(raw)
                if not isinstance(parsed, list):
                    raise ValueError("CORS_ORIGINS JSON must be a list of strings")
                return [str(item).strip() for item in parsed if str(item).strip()]
            return [part.strip() for part in raw.split(",") if part.strip()]
        raise ValueError("CORS_ORIGINS must be a list or comma-separated string")

    @field_validator("data_dir", "secret_key_file", mode="before")
    @classmethod
    def validate_path(cls, value: Any) -> Path:
        """Ensure path settings are non-empty Path objects."""
        if isinstance(value, Path):
            return value
        if isinstance(value, str) and value.strip():
            return Path(value.strip())
        raise ValueError("Path setting cannot be empty")

    @property
    def workspaces_dir(self) -> Path:
        """Return the root directory for project workspaces."""
        return self.data_dir / "workspaces"
