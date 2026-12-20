"""Opt-in live debug benchmark (15 seeded-bug fixtures, skipped by default)."""

from __future__ import annotations

import os

import pytest

SEEDED_BUG_CASES = [
    ("off_by_one", "Fix off-by-one loop bound in pagination.py"),
    ("wrong_operator", "Fix subtraction instead of addition in calc.py"),
    ("null_handling", "Handle None input in user_formatter.py"),
    ("async_missing_await", "Await async repository call in service.py"),
    ("wrong_import", "Fix circular/wrong module import in api.py"),
    ("type_error_str_int", "Convert port string to int in config_loader.py"),
    ("dict_key_error", "Use safe .get() default in parser.py"),
    ("empty_list_guard", "Guard empty list in average()"),
    ("regex_escape", "Escape dot in domain regex"),
    ("timezone_naive", "Use UTC-aware datetime in expiry check"),
    ("ts_strict_null", "Narrow nullable user before accessing .email in TypeScript"),
    ("ts_async_return", "Fix Promise<User> return type in client.ts"),
    ("ts_build_export", "Export missing interface in types.ts"),
    ("bad_yaml_config", "Fix invalid YAML key in settings.yaml"),
    ("json_serialize_uuid", "Convert UUID to str before json.dumps"),
]


@pytest.mark.skipif(
    os.getenv("RUN_LIVE_DEBUG_EVAL") != "1",
    reason="Opt-in live debug benchmark (set RUN_LIVE_DEBUG_EVAL=1)",
)
def test_live_debug_benchmark_smoke() -> None:
    assert len(SEEDED_BUG_CASES) == 15
