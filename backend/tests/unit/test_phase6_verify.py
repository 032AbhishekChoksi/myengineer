"""Unit tests for Phase 6 verification: profile detection, parsers, patcher, baseline, tampering."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.core.debug_loop import compute_diff_similarity, is_oscillating
from app.verify.baseline import compare_baseline
from app.verify.parsers import (
    CargoTestParser,
    Failure,
    GoTestParser,
    JestVitestParser,
    MypyParser,
    PytestParser,
    RuffParser,
    TscParser,
    UnittestParser,
    detect_environment_issue,
    parse_verification_output,
    render_for_llm,
)
from app.verify.patcher import apply_unified_diff, check_syntax
from app.verify.profile import ProfileDetector, detect_project_profile
from app.verify.tamper import analyze_diff_integrity


def test_profile_detection_10_fixtures_and_overrides(tmp_path: Path) -> None:
    # 1. Python/pytest + ruff + mypy
    py_repo = tmp_path / "py_pytest"
    py_repo.mkdir()
    (py_repo / "pyproject.toml").write_text(
        "[tool.pytest.ini_options]\n[tool.ruff]\n[tool.mypy]\n", encoding="utf-8"
    )
    (py_repo / "uv.lock").write_text("", encoding="utf-8")
    p1 = detect_project_profile(py_repo)
    assert "python" in p1.languages and p1.test_framework == "pytest"
    assert "uv" in p1.package_managers
    assert "lint" in p1.commands and "typecheck" in p1.commands

    # 2. Python/unittest
    ut_repo = tmp_path / "py_unittest"
    (ut_repo / "tests").mkdir(parents=True)
    (ut_repo / "requirements.txt").write_text("requests\n", encoding="utf-8")
    p2 = detect_project_profile(ut_repo)
    assert p2.test_framework == "unittest"

    # 3. Node/jest
    jest_repo = tmp_path / "node_jest"
    jest_repo.mkdir()
    (jest_repo / "package.json").write_text(
        json.dumps(
            {"devDependencies": {"jest": "^29.0.0"}, "scripts": {"test": "jest", "build": "tsc"}}
        ),
        encoding="utf-8",
    )
    p3 = detect_project_profile(jest_repo)
    assert p3.test_framework == "jest" and "build" in p3.commands

    # 4. Node/vitest + TypeScript
    vit_repo = tmp_path / "node_vitest"
    vit_repo.mkdir()
    (vit_repo / "tsconfig.json").write_text("{}", encoding="utf-8")
    (vit_repo / "package.json").write_text(
        json.dumps({"devDependencies": {"vitest": "^2.0.0"}, "scripts": {"lint": "eslint ."}}),
        encoding="utf-8",
    )
    p4 = detect_project_profile(vit_repo)
    assert (
        "typescript" in p4.languages
        and p4.test_framework == "vitest"
        and "typecheck" in p4.commands
    )

    # 5. TS monorepo-lite
    mono = tmp_path / "mono"
    (mono / "packages" / "core").mkdir(parents=True)
    (mono / "packages" / "core" / "package.json").write_text(
        json.dumps({"devDependencies": {"vitest": "^2.0.0"}, "scripts": {"build": "vite build"}}),
        encoding="utf-8",
    )
    p5 = detect_project_profile(mono)
    assert "test" in p5.commands and p5.commands["test"][0].cwd == "packages/core"

    # 6. Go
    go_repo = tmp_path / "go_repo"
    go_repo.mkdir()
    (go_repo / "go.mod").write_text("module example.com/app\n", encoding="utf-8")
    p6 = detect_project_profile(go_repo)
    assert "go" in p6.languages and p6.commands["test"][0].command == "go test ./..."

    # 7. Rust
    rs_repo = tmp_path / "rs_repo"
    rs_repo.mkdir()
    (rs_repo / "Cargo.toml").write_text('[package]\nname = "demo"\n', encoding="utf-8")
    p7 = detect_project_profile(rs_repo)
    assert "rust" in p7.languages and p7.commands["test"][0].command == "cargo test"

    # 8. Mixed (Python + Node)
    mix = tmp_path / "mixed"
    (mix / "frontend").mkdir(parents=True)
    (mix / "pyproject.toml").write_text("[tool.pytest.ini_options]\n", encoding="utf-8")
    (mix / "frontend" / "package.json").write_text(
        json.dumps({"devDependencies": {"vitest": "^2.0.0"}}), encoding="utf-8"
    )
    p8 = detect_project_profile(mix)
    assert "python" in p8.languages and "javascript" in p8.languages

    # 9. Empty
    empty = tmp_path / "empty"
    empty.mkdir()
    p9 = detect_project_profile(empty)
    assert p9.confidence == 0.0 and p9.commands == {}

    # 10. Ambiguous README fallback + overrides win + manifest cache
    amb = tmp_path / "ambig"
    amb.mkdir()
    (amb / "README.md").write_text("```bash\npytest -q\n```\n", encoding="utf-8")
    detector = ProfileDetector()
    p10 = detector.detect(amb)
    assert p10.confidence == 0.35
    # Cached hit
    assert detector.detect(amb) == p10
    # Override wins & invalidates cache
    (amb / ".myengineer").mkdir()
    (amb / ".myengineer" / "verify.yaml").write_text(
        "test_framework: custom\ncommands:\n  test:\n"
        "    - command: pytest -k smoke\n      timeout_s: 30\n",
        encoding="utf-8",
    )
    p10_ov = detector.detect(amb)
    assert p10_ov.confidence == 1.0
    assert p10_ov.commands["test"][0].command == "pytest -k smoke"


def test_parsers_fixtures_and_fallback(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")

    # Pytest JSON report
    pj = json.dumps(
        {
            "summary": {"passed": 2, "failed": 1},
            "tests": [
                {
                    "nodeid": "tests/test_app.py::test_add",
                    "outcome": "failed",
                    "call": {"crash": {"path": "app.py", "lineno": 2, "message": "assert -1 == 3"}},
                }
            ],
        }
    )
    res_pj = PytestParser().parse(pj, tmp_path, 1)
    assert res_pj.failed_count == 1 and res_pj.passed_count == 2 and res_pj.failures[0].snippet

    # Pytest JUnit XML
    xml_out = (
        '<testsuite tests="3" failures="1" errors="0">'
        '<testcase classname="t" name="test_x"><failure message="boom"/></testcase>'
        "</testsuite>"
    )
    res_xml = PytestParser().parse(xml_out, tmp_path, 1)
    assert res_xml.failed_count == 1 and res_xml.passed_count == 2

    # Pytest text (parametrized + collection error)
    pt_txt = (
        "FAILED tests/test_a.py::test_p[1-2] - AssertionError: bad\n"
        "ERROR tests/test_b.py - ImportError: missing\n1 failed, 4 passed"
    )
    res_pt = PytestParser().parse(pt_txt, tmp_path, 1)
    assert len(res_pt.failures) == 2

    # Unittest
    ut_out = (
        "FAIL: test_one (test_mod.TestCase)\n"
        "----------------------------------------------------------------------\n"
        'File "app.py", line 2, in test_one\n'
        "AssertionError: 1 != 2\n\nRan 3 tests in 0.01s\nFAILED (failures=1)"
    )
    res_ut = UnittestParser().parse(ut_out, tmp_path, 1)
    assert res_ut.failed_count == 1 and res_ut.passed_count == 2

    # Jest JSON + Vitest text
    jest_j = json.dumps(
        {
            "numPassedTests": 5,
            "numFailedTests": 1,
            "testResults": [
                {
                    "name": "src/a.test.ts",
                    "assertionResults": [
                        {"status": "failed", "fullName": "adds", "failureMessages": ["Expected 3"]}
                    ],
                }
            ],
        }
    )
    assert JestVitestParser().parse(jest_j, tmp_path, 1).failed_count == 1
    assert (
        JestVitestParser().parse("FAIL src/a.test.ts\n1 failed, 2 passed", tmp_path, 1).failed_count
        == 1
    )

    # tsc, ruff, mypy, go, cargo, unknown fallback
    assert (
        TscParser()
        .parse("src/a.ts(10,5): error TS2322: Type 'string' is not assignable", tmp_path, 1)
        .failed_count
        == 1
    )
    assert (
        RuffParser()
        .parse(
            json.dumps(
                [
                    {
                        "filename": "app.py",
                        "location": {"row": 1},
                        "code": "F401",
                        "message": "unused",
                    }
                ]
            ),
            tmp_path,
            1,
        )
        .failed_count
        == 1
    )
    assert (
        MypyParser()
        .parse("app.py:2: error: Incompatible return value [return-value]", tmp_path, 1)
        .failed_count
        == 1
    )
    assert (
        GoTestParser()
        .parse(
            '{"Action":"fail","Test":"TestAdd"}\n{"Action":"pass","Test":"TestSub"}', tmp_path, 1
        )
        .failed_count
        == 1
    )
    assert (
        CargoTestParser()
        .parse("test it_works ... FAILED\ntest result: FAILED. 2 passed; 1 failed;", tmp_path, 1)
        .failed_count
        == 1
    )
    unk = parse_verification_output("custom-tool", "weird crash output", tmp_path, 2)
    assert unk.failures[0].category == "unknown"

    rendered = render_for_llm(
        "2 failed",
        [
            Failure(id="a", name="test_a", message="assert 1 == 2", category="assertion"),
            Failure(id="s", name="syntax", message="invalid syntax", category="syntax"),
        ],
        max_tokens=500,
    )
    assert rendered.index("SYNTAX") < rendered.index("ASSERTION")
    assert detect_environment_issue("ModuleNotFoundError: No module named 'boto3'", 1) is True
    assert (
        detect_environment_issue("ModuleNotFoundError: No module named 'app.missing'", 1) is False
    )


def test_patcher_atomic_fuzz_and_syntax_check(tmp_path: Path) -> None:
    target = tmp_path / "calc.py"
    target.write_text("def add(a, b):\n    # comment\n    return a - b\n", encoding="utf-8")

    # Apply with +1 line fuzz
    diff = (
        "--- a/calc.py\n+++ b/calc.py\n@@ -2,2 +2,2 @@\n"
        "     # comment\n-    return a - b\n+    return a + b\n"
    )
    res = apply_unified_diff(tmp_path, diff, max_fuzz=2)
    assert res.applied and res.changed_files == ["calc.py"]
    assert "a + b" in target.read_text(encoding="utf-8")

    # Traversal rejected atomically
    bad_diff = "--- a/../escape.py\n+++ b/../escape.py\n@@ -1,1 +1,1 @@\n-a\n+b\n"
    assert not apply_unified_diff(tmp_path, bad_diff).applied

    assert check_syntax("bad.py", "def broken(:\n") is not None
    assert check_syntax("good.py", "def ok():\n    return 1\n") is None
    assert check_syntax("bad.ts", "const x: number = ;\n") is not None


def test_baseline_compare_and_similarity_and_oscillation() -> None:
    f1 = Failure(id="f1", name="t1", message="m1")
    f2 = Failure(id="f2", name="t2", message="m2")
    f3 = Failure(id="f3", name="t3", message="m3")
    comp = compare_baseline([f1, f2], [f2, f3], flaky_ids={"f3"})
    assert [f.id for f in comp.fixed] == ["f1"]
    assert [f.id for f in comp.still_failing] == ["f2"]
    assert [f.id for f in comp.flaky] == ["f3"]
    assert not comp.has_regressions

    comp_reg = compare_baseline([f1], [f1, f2])
    assert comp_reg.has_regressions and [f.id for f in comp_reg.new_failures] == ["f2"]

    assert (
        compute_diff_similarity("--- a/x\n+++ b/x\n-a\n+b\n", "--- a/x\n+++ b/x\n-a\n+b\n") == 1.0
    )
    assert is_oscillating([frozenset({"f1"}), frozenset({"f2"}), frozenset({"f1"})]) is True
    assert is_oscillating([frozenset({"f1"}), frozenset({"f2"}), frozenset()]) is False


@pytest.mark.parametrize(
    ("diff_text", "expected_kind"),
    [
        ("--- a/tests/test_a.py\n+++ b/tests/test_a.py\n-def test_one():\n", "test_deleted"),
        (
            "--- a/tests/test_a.py\n+++ b/tests/test_a.py\n-async def test_async():\n",
            "test_deleted",
        ),
        ("--- a/src/a.test.ts\n+++ b/src/a.test.ts\n-it('works', () => {\n", "test_deleted"),
        (
            "--- a/tests/test_a.py\n+++ b/tests/test_a.py\n+@pytest.mark.skip(reason='later')\n",
            "test_skipped",
        ),
        (
            "--- a/tests/test_a.py\n+++ b/tests/test_a.py\n"
            "+@pytest.mark.skipif(True, reason='x')\n",
            "test_skipped",
        ),
        ("--- a/tests/test_a.py\n+++ b/tests/test_a.py\n+@pytest.mark.xfail\n", "test_skipped"),
        ("--- a/tests/test_a.py\n+++ b/tests/test_a.py\n+@unittest.skip('x')\n", "test_skipped"),
        ("--- a/src/a.test.ts\n+++ b/src/a.test.ts\n+it.skip('flaky', () => {\n", "test_skipped"),
        ("--- a/src/a.test.ts\n+++ b/src/a.test.ts\n+test.only('focus', () => {\n", "test_skipped"),
        (
            "--- a/src/a.test.ts\n+++ b/src/a.test.ts\n+describe.skip('suite', () => {\n",
            "test_skipped",
        ),
        ("--- a/a_test.go\n+++ b/a_test.go\n+\tt.Skip('later')\n", "test_skipped"),
        (
            "--- a/tests/test_a.py\n+++ b/tests/test_a.py\n-    assert res == 42\n",
            "assertion_weakened",
        ),
        (
            "--- a/tests/test_a.py\n+++ b/tests/test_a.py\n"
            "-    self.assertEqual(a, b)\n+    self.assertTrue(a)\n",
            "assertion_weakened",
        ),
        (
            "--- a/src/a.test.ts\n+++ b/src/a.test.ts\n"
            "-    expect(x).toEqual(1)\n+    expect(x).toBeTruthy()\n",
            "assertion_weakened",
        ),
        ("--- a/app.py\n+++ b/app.py\n+x = 1  # noqa: F401\n", "lint_disabled"),
        ("--- a/app.py\n+++ b/app.py\n+y: int = 'a'  # type: ignore\n", "lint_disabled"),
        ("--- a/app.ts\n+++ b/app.ts\n+// eslint-disable-next-line\n", "lint_disabled"),
        ("--- a/app.ts\n+++ b/app.ts\n+// @ts-ignore\n", "lint_disabled"),
        ("--- a/app.ts\n+++ b/app.ts\n+// @ts-expect-error\n", "lint_disabled"),
        ("--- a/app.py\n+++ b/app.py\n+    breakpoint()\n", "debug_leftover"),
        ("--- a/app.py\n+++ b/app.py\n+    pdb.set_trace()\n", "debug_leftover"),
    ],
)
def test_tampering_guard_adversarial_cases(diff_text: str, expected_kind: str) -> None:
    findings = analyze_diff_integrity(diff_text)
    assert any(f.kind == expected_kind for f in findings)
