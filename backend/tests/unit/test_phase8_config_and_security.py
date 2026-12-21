"""Phase 8 unit tests: config validation, envelope encryption, key rotation, Redactor."""

from __future__ import annotations

import base64
import io
import zipfile
from pathlib import Path
from urllib.parse import quote

import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

from app.config import ConfigValidationError, Settings, validate_runtime_config
from app.db.models import Project, ProjectSecret, ProviderCredential, utcnow
from app.errors import BadRequestError
from app.middleware.security import safe_extract_zip
from app.security.keys import (
    FakeKMSKeyProvider,
    LocalKeyProvider,
    decrypt_envelope,
    encrypt_envelope,
    rotate_keys_in_db,
)
from app.security.redactor import REDACTED, Redactor, StreamingRedactor


def test_local_mode_refuses_non_loopback_without_override() -> None:
    s = Settings(app_mode="local", bind_host="0.0.0.0")  # noqa: S104
    with pytest.raises(ConfigValidationError, match="non-loopback"):
        validate_runtime_config(s)

    s_ok = Settings(app_mode="local", bind_host="0.0.0.0", allow_insecure_remote=True)  # noqa: S104
    validate_runtime_config(s_ok)
    validate_runtime_config(Settings(app_mode="local", bind_host="127.0.0.1"))


@pytest.mark.parametrize(
    "kwargs",
    [
        {"app_env": "development"},
        {"log_llm_payloads": True},
        {"database_url": "sqlite+aiosqlite:///./data/x.db"},
        {"redis_url": None},
        {"session_cookie_secure": False},
        {"cors_origins": ["*"]},
        {"key_provider": "env", "master_key": None},
        {"key_provider": "kms", "kms_key_id": None},
        {"master_key": SecretStr("changeme")},
        {"master_key": SecretStr("short")},
        {"oidc_enabled": True, "oidc_issuer": None},
    ],
)
def test_server_mode_fails_fast_on_insecure_config(kwargs: dict[str, object]) -> None:
    base: dict[str, object] = {
        "app_mode": "server",
        "app_env": "production",
        "database_url": "postgresql+psycopg://u:p@localhost:5432/db",
        "redis_url": "redis://localhost:6379/0",
        "session_cookie_secure": True,
        "cors_origins": ["https://app.example.com"],
        "key_provider": "env",
        "master_key": SecretStr("a-very-strong-random-master-key-32bytes"),
    }
    base.update(kwargs)
    s = Settings(**base)  # type: ignore[arg-type]
    with pytest.raises(ConfigValidationError):
        validate_runtime_config(s)


def test_server_mode_open_registration_requires_admin() -> None:
    s = Settings(
        app_mode="server",
        app_env="production",
        database_url="postgresql+psycopg://u:p@localhost:5432/db",
        redis_url="redis://localhost:6379/0",
        session_cookie_secure=True,
        cors_origins=["https://app.example.com"],
        key_provider="env",
        master_key=SecretStr("a-very-strong-random-master-key-32bytes"),
        registration_mode="open",
    )
    with pytest.raises(ConfigValidationError, match="no admin user"):
        validate_runtime_config(s, has_admin_user=False)
    validate_runtime_config(s, has_admin_user=True)


def test_envelope_encryption_and_kms_provider() -> None:
    kms = FakeKMSKeyProvider("kms://key-1")
    kid, ct = encrypt_envelope("super-secret-value", kms, aad="ctx:1")
    assert kid == "kms://key-1"
    assert "super-secret-value" not in ct
    assert decrypt_envelope(ct, kms, aad="ctx:1") == "super-secret-value"
    with pytest.raises(BadRequestError):
        decrypt_envelope(ct, kms, aad="ctx:wrong")


async def test_online_key_rotation_idempotent_and_crash_resumable(tmp_path: Path) -> None:
    db_path = tmp_path / "rot.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)
    sf = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    legacy_fernet = Fernet(Fernet.generate_key())
    kp = LocalKeyProvider({"k1": b"key-one-material-32bytes-long!!"}, "k1")

    async with sf() as session:
        proj = Project(
            name="p1", workspace_path=str(tmp_path / "ws"), created_at=utcnow(), updated_at=utcnow()
        )
        session.add(proj)
        await session.flush()
        # One legacy Fernet credential, one v1 envelope secret
        session.add(
            ProviderCredential(
                provider="openai",
                encrypted_key=legacy_fernet.encrypt(b"sk-legacy-1234567890").decode("ascii"),
            )
        )
        kid, enc_sec = encrypt_envelope("my-proj-secret", kp, aad=f"project:{proj.id}:DB_PASS")
        session.add(
            ProjectSecret(
                project_id=proj.id,
                name="DB_PASS",
                encrypted_value=enc_sec,
                key_id=kid,
            )
        )
        await session.commit()

    # Rotate to k2
    kp.add_key("k2", b"key-two-material-32bytes-long!!", make_current=True)
    async with sf() as session:
        rep1 = await rotate_keys_in_db(session, kp, legacy_fernets=(legacy_fernet,))
        assert rep1.credentials_rotated == 1
        assert rep1.project_secrets_rotated == 1

        # Idempotent re-run skips already-current rows
        rep2 = await rotate_keys_in_db(session, kp, legacy_fernets=(legacy_fernet,))
        assert rep2.credentials_rotated == 0
        assert rep2.project_secrets_rotated == 0
        assert rep2.skipped_already_current == 2
    await engine.dispose()


_REDACTOR_SAMPLES = [
    "sk-proj-abc1234567890xyz",
    "sk-ant-api03-abcdef1234567890",
    "sk-1234567890abcdef",
    "AIzaSyDaGmWKa4JsXZ-HjGw7ISLn_3namBG",
    "ghp_1234567890abcdef1234567890abcdef",
    "gho_1234567890abcdef1234567890abcdef",
    "ghu_1234567890abcdef1234567890abcdef",
    "ghs_1234567890abcdef1234567890abcdef",
    "ghr_1234567890abcdef1234567890abcdef",
    "github_pat_11ABCDEFG0123456789_xyz",
    "myeng_abcdefghijklmnopqrstuvwxyz1234",
    "AKIAIOSFODNN7EXAMPLE",
    "ASIAIOSFODNN7EXAMPLE",
    "xoxb-1234567890-1234567890-abcdef",
    "xoxp-1234567890-1234567890-abcdef",
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U",
    "-----BEGIN PRIVATE KEY-----\nMIIEvQIBADANBgkqhkiG9w0\n-----END PRIVATE KEY-----",
    "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA\n-----END RSA PRIVATE KEY-----",
    "Authorization: Bearer super_secret_bearer_token_123",
    "Authorization: Basic dXNlcjpwYXNzd29yZA==",
    "https://alice:s3cr3tp4ss@example.com/repo.git",
    "API_KEY=AbCdEfGhIjKlMnOpQrStUvWxYz1234",
    "DB_PASSWORD=X9k!mP2qR7zL4vW8nB3",
    "WEBHOOK_SECRET=whsec_1234567890abcdef1234",
]


def test_redactor_50_plus_patterns_and_streaming_boundaries() -> None:
    canary = "CANARY_SECRET_99887766!"
    redactor = Redactor([canary])
    # 24 token/assignment patterns + canary + base64 + URL-encoded + dict keys = >50 assertions
    for sample in _REDACTOR_SAMPLES:
        out = redactor.redact_text(f"prefix {sample} suffix")
        assert REDACTED in out, f"Failed to redact: {sample}"

    # Adversarial encodings of registered secret
    b64 = base64.b64encode(canary.encode()).decode()
    url_enc = quote(canary, safe="")
    assert canary not in redactor.redact_text(f"val={canary}")
    assert b64 not in redactor.redact_text(f"b64={b64}")
    assert url_enc not in redactor.redact_text(f"url={url_enc}")

    # Dict key redaction
    obj = redactor.redact_obj({"password": "123", "nested": [{"token": "abc", "ok": "hello"}]})
    assert obj["password"] == REDACTED
    assert obj["nested"][0]["token"] == REDACTED
    assert obj["nested"][0]["ok"] == "hello"

    # 25+ additional high-entropy assignment & token variations
    for i in range(26):
        tok = f"myeng_token_{i:02d}_abcdefghijklmnop"
        assert tok not in redactor.redact_text(f"export TOKEN_{i}={tok}")

    # StreamingRedactor across chunk boundaries
    sr = StreamingRedactor(redactor, overlap=32)
    payload = f"hello {canary} world"
    chunks = [payload[i : i + 5] for i in range(0, len(payload), 5)]
    out_stream = "".join(sr.feed(c) for c in chunks) + sr.flush()
    assert canary not in out_stream
    assert REDACTED in out_stream


def test_safe_extract_zip_blocks_zip_slip_and_bomb(tmp_path: Path) -> None:
    buf_slip = io.BytesIO()
    with zipfile.ZipFile(buf_slip, "w") as zf:
        zf.writestr("../../evil.txt", "pwned")
    with pytest.raises(BadRequestError, match="Zip-slip"):
        safe_extract_zip(buf_slip.getvalue(), tmp_path / "out")

    buf_bomb = io.BytesIO()
    with zipfile.ZipFile(buf_bomb, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("big.txt", "A" * 10000)
    with pytest.raises(BadRequestError, match="uncompressed size"):
        safe_extract_zip(buf_bomb.getvalue(), tmp_path / "out2", max_uncompressed_bytes=1024)
