"""Unified secret redaction for logs, events, prompts, tool outputs, and exports."""

from __future__ import annotations

import base64
import math
import re
from collections.abc import Iterable
from typing import Any
from urllib.parse import quote, quote_plus

REDACTED = "[REDACTED]"

# Common provider/platform token patterns
_TOKEN_PATTERNS: tuple[re.Pattern[str], ...] = (
    # OpenAI / Anthropic / Stripe / generic sk-
    re.compile(r"\bsk-(?:proj-|ant-[A-Za-z0-9_-]+-)?[A-Za-z0-9_-]{12,}\b"),
    # Google API keys
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"),
    # GitHub tokens (classic, OAuth, user-to-server, server-to-server, refresh, fine-grained)
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{16,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    # MyEngineer API tokens
    re.compile(r"\bmyeng_[A-Za-z0-9_-]{16,}\b"),
    # AWS Access Key ID
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    # Slack tokens
    re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{10,}\b"),
    # JWTs (header.payload.signature)
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
    # PEM private keys
    re.compile(
        r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----"
        r"[\s\S]*?"
        r"-----END (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----"
    ),
    # Bearer / Basic auth headers
    re.compile(r"(?i)\b(Authorization\s*:\s*(?:Bearer|Basic)\s+)([^\s\"']+)", re.IGNORECASE),
    # URL userinfo password (https://user:pass@host)
    re.compile(r"(https?://[^/\s:@]+:)([^/\s@]+)(@)"),
)

_SENSITIVE_KEY_PARTS = (
    "api_key",
    "apikey",
    "secret",
    "password",
    "passwd",
    "token",
    "authorization",
    "encrypted_key",
    "encrypted_value",
    "private_key",
    "client_secret",
    "webhook_secret",
)

# Assignment context: SECRET=value, api_key: "value", etc.
_ASSIGNMENT_RE = re.compile(
    r"(?i)\b([A-Z0-9_]*(?:KEY|SECRET|TOKEN|PASSWORD|PASSWD|AUTH|CREDENTIAL)[A-Z0-9_]*)"
    r"(\s*[:=]\s*['\"]?)([^\s'\"]{8,})(['\"]?)"
)


def _shannon_entropy(text: str) -> float:
    if not text:
        return 0.0
    freq: dict[str, int] = {}
    for ch in text:
        freq[ch] = freq.get(ch, 0) + 1
    length = len(text)
    return -sum((count / length) * math.log2(count / length) for count in freq.values())


def _is_sensitive_key(key: str) -> bool:
    lowered = key.lower()
    return any(part in lowered for part in _SENSITIVE_KEY_PARTS)


class Redactor:
    """Redacts registered secrets (including base64/URL encodings) and common token formats."""

    def __init__(self, secrets_to_mask: Iterable[str] = ()) -> None:
        self._exact: set[str] = set()
        self._variants: list[str] = []
        for s in secrets_to_mask:
            self.register_secret(s)

    def register_secret(self, value: str | None) -> None:
        """Register a secret value and its common encodings (base64, URL-encoded)."""
        if not value or len(value) < 6 or value in self._exact:
            return
        self._exact.add(value)
        variants = {value}
        b64 = base64.b64encode(value.encode("utf-8")).decode("ascii")
        b64_url = base64.urlsafe_b64encode(value.encode("utf-8")).decode("ascii")
        variants.add(b64)
        variants.add(b64.rstrip("="))
        variants.add(b64_url)
        variants.add(b64_url.rstrip("="))
        variants.add(quote(value, safe=""))
        variants.add(quote_plus(value))
        # Sort longest first so longer matches win
        merged = set(self._variants) | {v for v in variants if len(v) >= 6}
        self._variants = sorted(merged, key=len, reverse=True)

    @property
    def max_secret_len(self) -> int:
        if not self._variants:
            return 64
        return max(len(self._variants[0]), 64)

    def redact_text(self, text: str) -> str:
        """Redact all known secrets, token patterns, and high-entropy assignments."""
        if not text:
            return text
        out = text
        for variant in self._variants:
            if variant in out:
                out = out.replace(variant, REDACTED)

        for pat in _TOKEN_PATTERNS:
            if pat.groups == 2:
                out = pat.sub(rf"\1{REDACTED}", out)
            elif pat.groups == 3:
                out = pat.sub(rf"\1{REDACTED}\3", out)
            else:
                out = pat.sub(REDACTED, out)

        def _replace_assign(match: re.Match[str]) -> str:
            key, sep, val, quote_end = match.groups()
            if val == REDACTED:
                return match.group(0)
            if len(val) >= 12 and _shannon_entropy(val) >= 3.0:
                return f"{key}{sep}{REDACTED}{quote_end}"
            return match.group(0)

        out = _ASSIGNMENT_RE.sub(_replace_assign, out)
        return out

    def redact_obj(self, value: Any) -> Any:
        """Recursively redact secrets from dicts, lists, and strings."""
        if isinstance(value, str):
            return self.redact_text(value)
        if isinstance(value, dict):
            return {
                k: (REDACTED if _is_sensitive_key(str(k)) else self.redact_obj(v))
                for k, v in value.items()
            }
        if isinstance(value, list):
            return [self.redact_obj(item) for item in value]
        if isinstance(value, tuple):
            return tuple(self.redact_obj(item) for item in value)
        return value


class StreamingRedactor:
    """Buffers tail bytes across stream chunks so secrets split at boundaries are caught."""

    def __init__(self, redactor: Redactor, overlap: int | None = None) -> None:
        self._redactor = redactor
        self._overlap = overlap if overlap is not None else max(64, redactor.max_secret_len)
        self._buffer = ""

    def feed(self, chunk: str) -> str:
        """Process a stream chunk and return safe redacted prefix."""
        if not chunk:
            return ""
        self._buffer += chunk
        if len(self._buffer) <= self._overlap:
            return ""
        redacted = self._redactor.redact_text(self._buffer)
        emit_len = len(redacted) - self._overlap
        if emit_len <= 0:
            self._buffer = redacted
            return ""
        emit, self._buffer = redacted[:emit_len], redacted[emit_len:]
        return emit

    def flush(self) -> str:
        """Flush any remaining buffered text at stream end."""
        if not self._buffer:
            return ""
        out = self._redactor.redact_text(self._buffer)
        self._buffer = ""
        return out
