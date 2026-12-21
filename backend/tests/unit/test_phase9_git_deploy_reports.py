"""Phase 9 unit tests: CredentialLease, shadow-git, pre-push checks, deploy scan, PDF reports."""

from __future__ import annotations

import io
import json
import pickle
import subprocess
import uuid
from pathlib import Path

import httpx
import pytest
from pypdf import PdfReader

from app.deploy.providers import (
    FakeDeployProvider,
    StaticBundleDeployProvider,
    post_deploy_smoke_check,
    scan_artifact_dir,
)
from app.errors import BadRequestError
from app.git.service import (
    ShadowSnapshotManager,
    generate_pr_body,
    run_pre_push_checks,
    validate_branch_name,
    validate_checkout_tree,
    validate_prose_numbers,
)
from app.integrations.broker import CredentialLease, CredentialLeaseError
from app.reports.generator import (
    ReportData,
    render_html_report,
    render_markdown_report,
    render_pdf_report,
)
from app.research.fetch.fetcher import SafeFetcher


def test_credential_lease_refuses_serialization() -> None:
    canary = "ghp_CANARY_TOKEN_DO_NOT_SERIALIZE_123456"
    lease = CredentialLease(token=canary, provider="github", connection_id=uuid.uuid4())
    assert canary not in str(lease)
    assert canary not in repr(lease)
    with pytest.raises(CredentialLeaseError):
        pickle.dumps(lease)
    with pytest.raises(CredentialLeaseError):
        lease.__json__()
    with pytest.raises(TypeError):
        json.dumps(lease)
    assert lease.get_secret_for_host_call() == canary


def test_shadow_git_preserves_user_branch_history(tmp_path: Path) -> None:
    ws = tmp_path / "repo"
    ws.mkdir()
    subprocess.run(["git", "init"], cwd=ws, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Dev"], cwd=ws, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "d@e.com"], cwd=ws, check=True, capture_output=True
    )
    (ws / "app.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=ws, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "initial"], cwd=ws, check=True, capture_output=True)

    user_log_before = subprocess.check_output(["git", "log", "--oneline"], cwd=ws, text=True)

    shadow = ShadowSnapshotManager(ws, tmp_path / "shadow.git")
    (ws / "app.py").write_text("x = 2\n", encoding="utf-8")
    sha1 = shadow.commit_snapshot(1, "edit app")
    assert sha1 is not None
    (ws / "app.py").write_text("x = 3\n", encoding="utf-8")
    sha2 = shadow.commit_snapshot(2, "edit app again")
    assert sha2 is not None and sha2 != sha1

    user_log_after = subprocess.check_output(["git", "log", "--oneline"], cwd=ws, text=True)
    assert user_log_before == user_log_after


def test_checkout_safety_removes_escaping_symlink(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "secret.txt"
    outside.write_text("top-secret", encoding="utf-8")
    link = ws / "escape"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("Symlink creation requires elevated privileges on this Windows host")
    violations = validate_checkout_tree(ws)
    assert len(violations) == 1
    assert not link.exists()


def test_pre_push_checks_and_pr_body_validator() -> None:
    with pytest.raises(BadRequestError):
        validate_branch_name("main")
    assert validate_branch_name("myengineer/fix-1") == "myengineer/fix-1"

    bad = run_pre_push_checks(
        branch_name="main",
        default_branch="main",
        diff_text="API_KEY=ghp_1234567890abcdef1234567890abcdef",
        changed_files=[".github/workflows/deploy.yml"],
        verification_passed=False,
        unresolved_integrity_flags=1,
    )
    assert not bad.ok
    assert len(bad.blocking_reasons) == 4
    assert ".github/workflows/deploy.yml" in bad.high_risk_paths

    good = run_pre_push_checks(
        branch_name="myengineer/feat",
        default_branch="main",
        diff_text="+print('hello')\n",
        changed_files=["src/app.py"],
        verification_passed=True,
        unresolved_integrity_flags=0,
    )
    assert good.ok

    body = generate_pr_body(
        goal="Add feature",
        prose_summary="Added feature cleanly.",
        files_changed=["src/app.py"],
        tests_passed=12,
        tests_failed=0,
    )
    assert "Tests passed: **12**" in body
    assert validate_prose_numbers(
        "All 12 tests passed and 0 tests failed.", expected={"tests_passed": 12, "tests_failed": 0}
    )
    assert not validate_prose_numbers("0 tests failed", expected={"tests_failed": 2})


async def test_deploy_artifact_scan_providers_and_smoke_check(tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<h1>Hello</h1>", encoding="utf-8")
    (dist / ".env").write_text("SECRET=123", encoding="utf-8")

    bad_scan = scan_artifact_dir(dist)
    assert not bad_scan.ok
    assert any(".env" in r for r in bad_scan.blocking_reasons)

    (dist / ".env").unlink()
    good_scan = scan_artifact_dir(dist)
    assert good_scan.ok and good_scan.file_count == 1

    fake = FakeDeployProvider()
    prev = await fake.deploy(dist, target="preview")
    assert prev.target == "preview"
    prod = await fake.promote(prev.provider_deploy_id)
    assert prod.target == "production"

    bundle = StaticBundleDeployProvider()
    b_res = await bundle.deploy(dist)
    assert b_res.url.startswith("bundle://")

    async def _resolver(_h: str, _p: int) -> list[str]:
        return ["93.184.216.34"]

    transport = httpx.MockTransport(lambda _r: httpx.Response(200, text="<h1>Hello</h1>"))
    sf = SafeFetcher(
        respect_robots=False, min_domain_interval_s=0.0, resolver=_resolver, transport=transport
    )
    smoke = await post_deploy_smoke_check("https://example.com/", fetcher=sf)
    assert smoke["ok"] is True and smoke["status"] == 200


def test_deterministic_pdf_and_html_reports_with_zero_network() -> None:
    data = ReportData(
        project_name="MyApp",
        overview="Built API and UI.",
        how_to_run="pytest -q",
        architecture="FastAPI + React",
        tasks_completed=3,
        tasks_failed=0,
        tests_passed=42,
        tests_failed=0,
        total_cost_usd=0.1234,
        files_changed=["app/main.py"],
        decisions=["Use SQLModel"],
        sources=["https://fastapi.tiangolo.com"],
    )
    md = render_markdown_report(data)
    html_out = render_html_report(data)
    assert "<img" not in html_out
    assert "42" in md

    pdf1 = render_pdf_report(data)
    pdf2 = render_pdf_report(data)
    assert pdf1 == pdf2  # deterministic output
    reader = PdfReader(io.BytesIO(pdf1))
    extracted = "\n".join(page.extract_text() or "" for page in reader.pages)
    assert "Overview" in extracted
    assert "Execution" in extracted
    assert "42" in extracted
