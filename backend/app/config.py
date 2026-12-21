"""Application configuration via pydantic-settings."""

from __future__ import annotations

import ipaddress
import json
from pathlib import Path
from typing import Any, Literal

import structlog
from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_WEAK_SECRET_VALUES = frozenset(
    {
        "",
        "changeme",
        "secret",
        "dev",
        "development",
        "test",
        "password",
        "myengineer",
        "default",
        "insecure",
    }
)


class ConfigValidationError(ValueError):
    """Raised when application configuration violates security invariants."""


class Settings(BaseSettings):
    """Typed application settings loaded from environment variables or `.env`."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_env: Literal["development", "test", "production"] = "development"
    app_mode: Literal["local", "server"] = "local"
    app_version: str = "0.1.0"
    bind_host: str = "127.0.0.1"
    allow_insecure_remote: bool = False
    database_url: str = "sqlite+aiosqlite:///./data/myengineer.db"
    redis_url: str | None = None
    data_dir: Path = Path("./data")
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173"]
    )
    secret_key_file: Path = Path("./data/secret.key")
    fernet_secret_key: SecretStr | None = None
    key_provider: Literal["env", "file", "kms"] = "file"
    master_key: SecretStr | None = None
    master_key_file: Path = Path("./data/master.key")
    kms_key_id: str | None = None
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    log_llm_payloads: bool = False

    # Phase 8: Auth, Sessions, MFA, OIDC
    session_cookie_name: str = "myengineer_session"
    session_cookie_secure: bool = False
    session_idle_ttl_s: int = 43200  # 12h
    session_abs_ttl_s: int = 604800  # 7d
    registration_mode: Literal["closed", "invite", "open"] = "closed"
    require_admin_mfa: bool = False
    argon2_time_cost: int = 3
    argon2_memory_cost: int = 65536
    argon2_parallelism: int = 4
    breached_passwords_file: Path | None = None

    oidc_enabled: bool = False
    oidc_issuer: str | None = None
    oidc_client_id: str | None = None
    oidc_client_secret: SecretStr | None = None
    oidc_jwks_url: str | None = None
    oidc_role_claim: str = "roles"
    oidc_admin_role: str = "admin"

    # Phase 8: Sandbox v2, Workers, Observability
    sandbox_runtime: Literal["runc", "runsc", "kata"] = "runc"
    sandbox_seccomp_profile: Path | None = None
    worker_heartbeat_s: int = 10
    worker_lease_ttl_s: int = 60
    worker_recovery_policy: Literal["interrupt", "resume_from_last_step"] = "interrupt"
    otel_enabled: bool = False
    otel_endpoint: str | None = None
    otel_sample_rate: float = 0.1
    sentry_dsn: SecretStr | None = None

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


def is_loopback_host(host: str) -> bool:
    """Return True if host is a loopback address (127.0.0.1, ::1, localhost)."""
    cleaned = host.strip().lower()
    if cleaned in {"localhost", "127.0.0.1", "::1"}:
        return True
    try:
        return ipaddress.ip_address(cleaned).is_loopback
    except ValueError:
        return False


def _check_secret_strength(secret: SecretStr | None, name: str) -> None:
    if secret is None:
        return
    val = secret.get_secret_value().strip()
    if val.lower() in _WEAK_SECRET_VALUES or len(val) < 16:
        raise ConfigValidationError(
            f"{name} is weak or uses a default value (minimum 16 characters required)"
        )


def validate_runtime_config(
    settings: Settings,
    *,
    has_admin_user: bool | None = None,
) -> None:
    """Fail fast on insecure deployment configurations."""
    logger = structlog.get_logger("app.config")

    if settings.app_mode == "local":
        if not is_loopback_host(settings.bind_host):
            if not settings.allow_insecure_remote:
                raise ConfigValidationError(
                    f"APP_MODE=local refuses to bind to non-loopback host '{settings.bind_host}'. "
                    "Set ALLOW_INSECURE_REMOTE=true or use APP_MODE=server."
                )
            logger.warning(
                "insecure_local_remote_bind",
                bind_host=settings.bind_host,
                message="APP_MODE=local bound to non-loopback host with ALLOW_INSECURE_REMOTE=true",
            )
        return

    # APP_MODE=server strict checks
    errors: list[str] = []
    if settings.app_env == "development":
        errors.append("APP_MODE=server cannot run with APP_ENV=development")
    if settings.log_llm_payloads:
        errors.append("LOG_LLM_PAYLOADS=true is forbidden in APP_MODE=server")
    if settings.database_url.startswith("sqlite"):
        errors.append(
            "APP_MODE=server requires PostgreSQL (SQLite is not supported in server mode)"
        )
    if not settings.redis_url:
        errors.append("APP_MODE=server requires REDIS_URL to be configured")
    if not settings.session_cookie_secure:
        errors.append("APP_MODE=server requires SESSION_COOKIE_SECURE=true")
    if "*" in settings.cors_origins:
        errors.append("Wildcard CORS origin '*' is forbidden with credentials in APP_MODE=server")
    if settings.key_provider == "env" and settings.master_key is None:
        errors.append("KEY_PROVIDER=env requires MASTER_KEY in APP_MODE=server")
    if settings.key_provider == "kms" and not settings.kms_key_id:
        errors.append("KEY_PROVIDER=kms requires KMS_KEY_ID in APP_MODE=server")
    if settings.registration_mode == "open" and has_admin_user is False:
        errors.append(
            "REGISTRATION_MODE=open with no admin user is forbidden; bootstrap an admin first"
        )
    if settings.oidc_enabled and (not settings.oidc_issuer or not settings.oidc_client_id):
        errors.append("OIDC_ENABLED=true requires OIDC_ISSUER and OIDC_CLIENT_ID")

    _check_secret_strength(settings.master_key, "MASTER_KEY")
    _check_secret_strength(settings.fernet_secret_key, "FERNET_SECRET_KEY")

    if errors:
        raise ConfigValidationError("Invalid server configuration: " + "; ".join(errors))
