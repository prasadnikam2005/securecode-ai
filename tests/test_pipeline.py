from __future__ import annotations

from typing import Any, Dict, List

import pytest

from modules import pipeline
from modules.code_synthesis import CodeSynthesisResult
from utils.dependency_policy import DependencyMode


def _clean_analysis(
    *,
    bandit_issues: int = 0,
    pylint_issues: int = 0,
    analysis_status: str = "success",
    missing_modules: List[str] | None = None,
) -> Dict[str, Any]:
    missing = missing_modules or []
    return {
        "dependencies": {
            "imported_modules": missing,
            "stdlib_modules": [],
            "third_party_modules": missing,
            "missing_modules": missing,
            "install_command": f"pip install {' '.join(missing)}" if missing else "",
            "notes": [],
        },
        "bandit": {
            "status": "error" if analysis_status == "error" else "success",
            "output": "issue" if bandit_issues else "No issues found.",
            "issues": [{"test_id": "B105", "issue_text": "hardcoded password", "severity": "MEDIUM"}]
            if bandit_issues
            else [],
            "summary": {"issues_total": bandit_issues},
        },
        "pylint": {
            "status": "error" if analysis_status == "error" else "success",
            "output": "C0103 bad name" if pylint_issues else "No code-quality issues found.",
            "messages": [{"line": 1, "rule": "C0103", "severity": "LOW", "message": "bad name"}]
            if pylint_issues
            else [],
            "environment_messages": [],
            "summary": {"code_message_count": pylint_issues, "score": 8.0 if pylint_issues else 10.0},
        },
        "semgrep": {
            "status": "error" if analysis_status == "error" else ("skipped" if analysis_status == "partial" else "success"),
            "output": "No issues found.",
            "findings": [],
            "summary": {"findings_total": 0},
        },
        "summary": {
            "bandit_issues": bandit_issues,
            "semgrep_findings": 0,
            "pylint_issues": pylint_issues,
            "pylint_score": 8.0 if pylint_issues else 10.0,
            "dependency_missing_count": len(missing),
            "total_static_issues": bandit_issues + pylint_issues,
            "analysis_status": analysis_status,
            "tool_statuses": {
                "bandit": "error" if analysis_status == "error" else "success",
                "pylint": "error" if analysis_status == "error" else "success",
                "semgrep": "error" if analysis_status == "error" else ("skipped" if analysis_status == "partial" else "success"),
            },
        },
    }


class TestStageOrderingAndNoDuplicateCalls:
    def test_clean_text_prompt_pipeline_single_pass_no_duplicates(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        call_counts = {"dep": 0, "static": 0, "gen_code": 0, "exec": 0, "gen_tests": 0, "run_tests": 0}
        stages: List[str] = []

        monkeypatch.setattr(
            pipeline,
            "generate_code_with_metadata",
            lambda _prompt: (
                call_counts.__setitem__("gen_code", call_counts["gen_code"] + 1),
                stages.append("generate_code"),
                CodeSynthesisResult(
                    ok=True,
                    raw_output="def add(a, b):\n    return a + b\n",
                    extracted_code="def add(a, b):\n    return a + b\n",
                    validated_code="def add(a, b):\n    return a + b\n",
                    syntax_valid=True,
                    model="groq-mock",
                    latency_ms=25,
                ),
            )[2],
        )
        monkeypatch.setattr(
            pipeline,
            "dependency_summary",
            lambda _code: (
                call_counts.__setitem__("dep", call_counts["dep"] + 1),
                stages.append("dependency"),
                {"imported_modules": [], "stdlib_modules": [], "third_party_modules": [], "missing_modules": [], "notes": []},
            )[2],
        )
        monkeypatch.setattr(
            pipeline,
            "run_full_analysis",
            lambda _code, dep_report=None: (
                call_counts.__setitem__("static", call_counts["static"] + 1),
                stages.append("static"),
                _clean_analysis(),
            )[2],
        )
        monkeypatch.setattr(
            pipeline,
            "run_code_safely",
            lambda _code, timeout=10: (
                call_counts.__setitem__("exec", call_counts["exec"] + 1),
                stages.append("dynamic"),
                {"status": "success", "output": "ok", "errors": None, "returncode": 0},
            )[2],
        )
        monkeypatch.setattr(
            pipeline,
            "generate_tests",
            lambda _code: (
                call_counts.__setitem__("gen_tests", call_counts["gen_tests"] + 1),
                stages.append("gen_tests"),
                "import target\ndef test_add(): assert target.add(1, 2) == 3\n",
            )[2],
        )
        monkeypatch.setattr(
            pipeline,
            "run_tests",
            lambda _code, _tests, timeout=30: (
                call_counts.__setitem__("run_tests", call_counts["run_tests"] + 1),
                stages.append("run_tests"),
                {"status": "success", "output": "1 passed", "errors": None, "summary": {"passed": 1, "failed": 0, "skipped": 0, "errors": 0, "generated_tests": 1}},
            )[2],
        )

        report = pipeline.run_pipeline(text_prompt="add two numbers")
        assert report.status == "success"
        assert report.llm_generation.model == "groq-mock"
        assert report.llm_generation.latency_ms == 25
        assert call_counts == {"dep": 1, "static": 1, "gen_code": 1, "exec": 1, "gen_tests": 1, "run_tests": 1}
        assert stages == ["generate_code", "dependency", "static", "dynamic", "gen_tests", "run_tests"]

    def test_security_and_style_fixes_trigger_static_reanalysis(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        analysis_calls: List[str] = []

        def fake_dep(_code: str) -> Dict[str, Any]:
            return {"imported_modules": [], "stdlib_modules": [], "third_party_modules": [], "missing_modules": [], "notes": []}

        def fake_static(code: str, dep_report=None) -> Dict[str, Any]:
            analysis_calls.append(code.strip())
            if "SECRET" in code:
                return _clean_analysis(bandit_issues=1)
            if "badStyle" in code:
                return _clean_analysis(pylint_issues=1)
            return _clean_analysis()

        def fake_fix(code: str, _feedback: str) -> CodeSynthesisResult:
            if "SECRET" in code:
                new_code = "def f(badStyle):\n    return badStyle\n"
            else:
                new_code = "def f(good_style):\n    return good_style\n"
            return CodeSynthesisResult(ok=True, raw_output=new_code, extracted_code=new_code, validated_code=new_code, syntax_valid=True)

        monkeypatch.setattr(pipeline, "dependency_summary", fake_dep)
        monkeypatch.setattr(pipeline, "run_full_analysis", fake_static)
        monkeypatch.setattr(pipeline, "fix_code_with_metadata", fake_fix)
        monkeypatch.setattr(pipeline, "run_code_safely", lambda _c, timeout=10: {"status": "success", "output": "ok", "errors": None, "returncode": 0})
        monkeypatch.setattr(pipeline, "generate_tests", lambda _c: "def test_ok(): assert True\n")
        monkeypatch.setattr(pipeline, "run_tests", lambda _c, _t, timeout=30: {"status": "success", "output": "1 passed", "errors": None, "summary": {"passed": 1, "failed": 0, "skipped": 0, "errors": 0, "generated_tests": 1}})

        report = pipeline.run_pipeline(code_input="SECRET = 'abc'\ndef f(badStyle):\n    return badStyle\n")
        assert report.status == "success"
        assert len(analysis_calls) == 3
        assert "good_style" in report.final_code
        assert report.analysis_summary.total_static_issues == 0


class TestDependencyPolicyOrchestration:
    @pytest.mark.parametrize(
        ("mode", "allow_install", "expected_should_install"),
        [
            (DependencyMode.STRICT, False, False),
            (DependencyMode.INSTALL, False, False),
            (DependencyMode.INSTALL, True, True),
        ],
    )
    def test_strict_and_install_modes_block_execution_and_never_install(
        self,
        monkeypatch: pytest.MonkeyPatch,
        mode: DependencyMode,
        allow_install: bool,
        expected_should_install: bool,
    ) -> None:
        exec_called = {"count": 0}
        monkeypatch.setattr(
            pipeline,
            "dependency_summary",
            lambda _c: {"imported_modules": ["nonexistent_pkg"], "stdlib_modules": [], "third_party_modules": ["nonexistent_pkg"], "missing_modules": ["nonexistent_pkg"], "install_command": "pip install nonexistent_pkg", "notes": []},
        )
        monkeypatch.setattr(pipeline, "run_full_analysis", lambda _c, dep_report=None: _clean_analysis(missing_modules=["nonexistent_pkg"]))
        monkeypatch.setattr(pipeline, "run_code_safely", lambda *_a, **_kw: exec_called.__setitem__("count", 1))
        monkeypatch.setattr(pipeline, "generate_tests", lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("generate_tests must not run")))

        report = pipeline.run_pipeline(
            code_input="import nonexistent_pkg\nprint(1)\n",
            dependency_mode=mode,
            allow_install=allow_install,
        )
        assert report.status == "dependency_blocked"
        assert report.dependency_decision["should_install"] is expected_should_install
        assert exec_called["count"] == 0
        assert report.pytest["status"] == "skipped"

    def test_fallback_mode_rewrites_to_stdlib_and_runs_only_when_resolved(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            pipeline,
            "dependency_summary",
            lambda code: {
                "imported_modules": ["requests"] if "requests" in code else ["urllib"],
                "stdlib_modules": [] if "requests" in code else ["urllib"],
                "third_party_modules": ["requests"] if "requests" in code else [],
                "missing_modules": ["requests"] if "requests" in code else [],
                "notes": [],
            },
        )
        monkeypatch.setattr(
            pipeline,
            "run_full_analysis",
            lambda code, dep_report=None: _clean_analysis(missing_modules=["requests"] if "requests" in code else []),
        )
        monkeypatch.setattr(
            pipeline,
            "fix_code_with_metadata",
            lambda _code, _fb: CodeSynthesisResult(
                ok=True,
                raw_output="import urllib.request\nprint('ok')\n",
                extracted_code="import urllib.request\nprint('ok')\n",
                validated_code="import urllib.request\nprint('ok')\n",
                syntax_valid=True,
            ),
        )
        monkeypatch.setattr(pipeline, "run_code_safely", lambda _c, timeout=10: {"status": "success", "output": "ok", "errors": None, "returncode": 0})
        monkeypatch.setattr(pipeline, "generate_tests", lambda _c: "def test_ok(): assert True\n")
        monkeypatch.setattr(pipeline, "run_tests", lambda _c, _t, timeout=30: {"status": "success", "output": "1 passed", "errors": None, "summary": {"passed": 1, "failed": 0, "skipped": 0, "errors": 0, "generated_tests": 1}})

        resolved = pipeline.run_pipeline(code_input="import requests\nprint(1)\n", dependency_mode=DependencyMode.FALLBACK)
        assert resolved.status == "success"
        assert "urllib.request" in resolved.final_code

        # If rewrite fails to eliminate missing deps, execution stays blocked
        monkeypatch.setattr(
            pipeline,
            "fix_code_with_metadata",
            lambda _code, _fb: CodeSynthesisResult(ok=False, error="syntax error"),
        )
        blocked = pipeline.run_pipeline(code_input="import requests\nprint(1)\n", dependency_mode=DependencyMode.FALLBACK)
        assert blocked.status == "dependency_blocked"


class TestRuntimeFixVerificationAndOutcomeStatuses:
    def test_runtime_fix_verified_by_reexecution_before_success(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(pipeline, "dependency_summary", lambda _c: {"missing_modules": [], "notes": []})
        monkeypatch.setattr(pipeline, "run_full_analysis", lambda _c, dep_report=None: _clean_analysis())

        exec_calls: List[str] = []

        def fake_exec(code: str, timeout: int = 10) -> Dict[str, Any]:
            exec_calls.append(code)
            if "1 / 0" in code:
                return {"status": "failed", "output": None, "errors": "ZeroDivisionError", "returncode": 1}
            return {"status": "success", "output": "safe", "errors": None, "returncode": 0}

        monkeypatch.setattr(pipeline, "run_code_safely", fake_exec)
        monkeypatch.setattr(pipeline, "explain_bug_details", lambda _c, _e: {"explanation": "Division by zero", "latency_ms": 12, "model": "groq-mock"})
        monkeypatch.setattr(
            pipeline,
            "suggest_fix",
            lambda _c, _e: {"ok": True, "verified": False, "status": "suggested_unverified", "code": "def f():\n    return 0\n"},
        )
        monkeypatch.setattr(pipeline, "generate_tests", lambda code: (assert_has := "return 0" in code) and "def test_f(): assert True\n")
        monkeypatch.setattr(pipeline, "run_tests", lambda _c, _t, timeout=30: {"status": "success", "output": "1 passed", "errors": None, "summary": {"passed": 1, "failed": 0, "skipped": 0, "errors": 0, "generated_tests": 1}})

        report = pipeline.run_pipeline(code_input="def f():\n    return 1 / 0\n")
        assert len(exec_calls) == 2
        assert report.fix_verification["verified"] is True
        assert report.fix_verification["status"] == "verified_by_execution"
        assert report.final_code == "def f():\n    return 0\n"
        assert report.status == "success"

    def test_failed_runtime_fix_reexecution_cannot_report_success(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(pipeline, "dependency_summary", lambda _c: {"missing_modules": [], "notes": []})
        monkeypatch.setattr(pipeline, "run_full_analysis", lambda _c, dep_report=None: _clean_analysis())
        monkeypatch.setattr(
            pipeline,
            "run_code_safely",
            lambda _c, timeout=10: {"status": "failed", "output": None, "errors": "RuntimeError", "returncode": 1},
        )
        monkeypatch.setattr(pipeline, "explain_bug_details", lambda _c, _e: {"explanation": "Still fails", "latency_ms": 10, "model": "groq-mock"})
        monkeypatch.setattr(
            pipeline,
            "suggest_fix",
            lambda _c, _e: {"ok": True, "verified": False, "status": "suggested_unverified", "code": "def f():\n    raise RuntimeError('still broken')\n"},
        )
        monkeypatch.setattr(pipeline, "generate_tests", lambda _c: "def test_f(): assert True\n")
        monkeypatch.setattr(pipeline, "run_tests", lambda _c, _t, timeout=30: {"status": "success", "output": "1 passed", "errors": None, "summary": {"passed": 1, "failed": 0, "skipped": 0, "errors": 0, "generated_tests": 1}})

        report = pipeline.run_pipeline(code_input="def f():\n    raise RuntimeError('broken')\n")
        assert report.status == "execution_failed"
        assert report.fix_verification["suggested"] is True
        assert report.fix_verification["verified"] is False
        assert report.fix_verification["status"] == "suggested_failed_execution"
        assert report.fixed_code == ""
        assert "still broken" not in report.final_code

    def test_outcome_mapping_for_sandbox_timeout_static_partial_and_test_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(pipeline, "dependency_summary", lambda _c: {"missing_modules": [], "notes": []})
        monkeypatch.setattr(pipeline, "run_full_analysis", lambda _c, dep_report=None: _clean_analysis())
        monkeypatch.setattr(pipeline, "generate_tests", lambda _c: "def test_f(): assert True\n")

        # 1) Sandbox unavailable -> skips debugger & test generation
        monkeypatch.setattr(
            pipeline,
            "run_code_safely",
            lambda _c, timeout=10: {"status": "error", "output": None, "errors": "Docker daemon is not available.", "returncode": -1},
        )
        sbx_report = pipeline.run_pipeline(code_input="x = 1\n")
        assert sbx_report.status == "sandbox_unavailable"
        assert sbx_report.pytest["status"] == "skipped"

        # 2) Timeout -> timeout status
        monkeypatch.setattr(
            pipeline,
            "run_code_safely",
            lambda _c, timeout=10: {"status": "timeout", "output": None, "errors": "Execution timed out.", "returncode": -1},
        )
        monkeypatch.setattr(pipeline, "run_tests", lambda _c, _t, timeout=30: {"status": "success", "output": "1 passed", "errors": None, "summary": {"passed": 1}})
        to_report = pipeline.run_pipeline(code_input="x = 1\n")
        assert to_report.status == "timeout"

        # 3) Test failure -> test_failed
        monkeypatch.setattr(
            pipeline,
            "run_code_safely",
            lambda _c, timeout=10: {"status": "success", "output": "ok", "errors": None, "returncode": 0},
        )
        monkeypatch.setattr(
            pipeline,
            "run_tests",
            lambda _c, _t, timeout=30: {"status": "failed", "output": "1 failed", "errors": "AssertionError", "summary": {"passed": 0, "failed": 1}},
        )
        tf_report = pipeline.run_pipeline(code_input="x = 1\n")
        assert tf_report.status == "test_failed"

        # 4) All static tools error -> static_analysis_failed
        monkeypatch.setattr(pipeline, "run_full_analysis", lambda _c, dep_report=None: _clean_analysis(analysis_status="error"))
        monkeypatch.setattr(
            pipeline,
            "run_tests",
            lambda _c, _t, timeout=30: {"status": "success", "output": "1 passed", "errors": None, "summary": {"passed": 1}},
        )
        sa_err_report = pipeline.run_pipeline(code_input="x = 1\n")
        assert sa_err_report.status == "static_analysis_failed"

        # 5) Partial static analysis -> partial_success
        monkeypatch.setattr(pipeline, "run_full_analysis", lambda _c, dep_report=None: _clean_analysis(analysis_status="partial"))
        sa_partial_report = pipeline.run_pipeline(code_input="x = 1\n")
        assert sa_partial_report.status == "partial_success"

    def test_executed_fix_failing_pytest_is_never_marked_verified(self, monkeypatch):
        original = "def average(nums):\n    return sum(nums) / len(nums)\n"
        candidate = "def average(nums):\n    if not nums:\n        raise ValueError('empty')\n    return sum(nums) / len(nums)\n"
        monkeypatch.setattr(pipeline, "dependency_summary", lambda _c: {"missing_modules": [], "notes": []})
        monkeypatch.setattr(pipeline, "run_full_analysis", lambda _c, dep_report=None: _clean_analysis())
        monkeypatch.setattr(pipeline, "explain_bug_details", lambda _c, _e: {"explanation": "Division by zero", "latency_ms": 10, "model": "groq-mock"})
        monkeypatch.setattr(
            pipeline,
            "run_code_safely",
            lambda code, **_kw: (
                {"status": "runtime_error", "output": "", "errors": "ZeroDivisionError", "returncode": 1}
                if code == original
                else {"status": "success", "output": "ok", "errors": "", "returncode": 0}
            ),
        )
        monkeypatch.setattr(
            pipeline,
            "suggest_fix",
            lambda _c, _e, expected_behavior="": {
                "ok": True,
                "code": candidate,
                "syntax_valid": True,
                "verified": False,
                "status": "suggested_unverified",
                "preserved_original": False,
                "error": "",
                "contract_status": "preserves_contract",
                "semantic_change": False,
                "ambiguous": False,
                "rationale": "Raise ValueError on empty input.",
            },
        )
        monkeypatch.setattr(
            pipeline,
            "generate_tests",
            lambda _c, **_kw: "def test_average_empty():\n    assert False\n",
        )
        monkeypatch.setattr(
            pipeline,
            "run_tests",
            lambda _c, _t, **_kw: {"status": "failed", "output": "1 failed", "errors": "AssertionError", "returncode": 1, "summary": {"passed": 0, "failed": 1, "skipped": 0, "errors": 0, "generated_tests": 1}},
        )

        report = pipeline.run_pipeline(code_input=original)
        assert report.status == "test_failed"
        assert report.fix_verification["suggested"] is True
        assert report.fix_verification["executed"] is True
        assert report.fix_verification["verified"] is False
        assert report.fix_verification["status"] == "executed_failed_tests"
        assert report.fixed_code == ""
        assert report.final_code == original

    def test_ambiguous_empty_list_fix_preserved_as_unverified_and_keeps_test_failed(self, monkeypatch):
        original = "def average(nums):\n    return sum(nums) / len(nums)\n"
        candidate = "def average(nums):\n    if not nums:\n        return 0.0\n    return sum(nums) / len(nums)\n"
        monkeypatch.setattr(pipeline, "dependency_summary", lambda _c: {"missing_modules": [], "notes": []})
        monkeypatch.setattr(pipeline, "run_full_analysis", lambda _c, dep_report=None: _clean_analysis())
        monkeypatch.setattr(pipeline, "explain_bug_details", lambda _c, _e: {"explanation": "Division by zero", "latency_ms": 10, "model": "groq-mock"})
        monkeypatch.setattr(
            pipeline,
            "run_code_safely",
            lambda code, **_kw: (
                {"status": "runtime_error", "output": "", "errors": "ZeroDivisionError", "returncode": 1}
                if code == original
                else {"status": "success", "output": "0.0", "errors": "", "returncode": 0}
            ),
        )
        monkeypatch.setattr(
            pipeline,
            "suggest_fix",
            lambda _c, _e, expected_behavior="": {
                "ok": True,
                "code": candidate,
                "syntax_valid": True,
                "verified": False,
                "status": "suggested_unverified",
                "preserved_original": False,
                "error": "",
                "contract_status": "ambiguous_semantic_change",
                "semantic_change": True,
                "ambiguous": True,
                "rationale": "Inserted silent fallback return value on empty input without explicit contract.",
            },
        )
        monkeypatch.setattr(
            pipeline,
            "generate_tests",
            lambda _c, **_kw: "def test_average_empty():\n    assert False\n",
        )
        monkeypatch.setattr(
            pipeline,
            "run_tests",
            lambda _c, _t, **_kw: {"status": "failed", "output": "10 passed, 1 failed", "errors": "", "returncode": 1, "summary": {"passed": 10, "failed": 1, "skipped": 0, "errors": 0, "generated_tests": 11}},
        )
        report_failed = pipeline.run_pipeline(code_input=original)
        assert report_failed.status == "test_failed"
        assert report_failed.fix_verification["suggested"] is True
        assert report_failed.fix_verification["executed"] is True
        assert report_failed.fix_verification["verified"] is False
        assert report_failed.fix_verification["ambiguous"] is True
        assert report_failed.fix_verification["contract_status"] == "ambiguous_semantic_change"
        assert report_failed.fix_verification["status"] == "executed_failed_tests"
        assert report_failed.final_code == original
        assert report_failed.fixed_code == ""

        # Even if generated tests pass, ambiguous change cannot be marked verified -> partial_success
        monkeypatch.setattr(
            pipeline,
            "run_tests",
            lambda _c, _t, **_kw: {"status": "success", "output": "5 passed", "errors": "", "returncode": 0, "summary": {"passed": 5, "failed": 0, "skipped": 0, "errors": 0, "generated_tests": 5}},
        )
        report_partial = pipeline.run_pipeline(code_input=original)
        assert report_partial.status == "partial_success"
        assert report_partial.fix_verification["verified"] is False
        assert report_partial.fix_verification["status"] == "executed_ambiguous_unverified"
        assert report_partial.final_code == original

    def test_explicit_expected_behavior_promotes_verified_fix_after_pytest(self, monkeypatch):
        original = "def average(nums):\n    return sum(nums) / len(nums)\n"
        candidate = "def average(nums):\n    if not nums:\n        return 0.0\n    return sum(nums) / len(nums)\n"
        monkeypatch.setattr(pipeline, "dependency_summary", lambda _c: {"missing_modules": [], "notes": []})
        monkeypatch.setattr(pipeline, "run_full_analysis", lambda _c, dep_report=None: _clean_analysis())
        monkeypatch.setattr(pipeline, "explain_bug_details", lambda _c, _e: {"explanation": "Division by zero", "latency_ms": 10, "model": "groq-mock"})
        monkeypatch.setattr(
            pipeline,
            "run_code_safely",
            lambda code, **_kw: (
                {"status": "runtime_error", "output": "", "errors": "ZeroDivisionError", "returncode": 1}
                if code == original
                else {"status": "success", "output": "0.0", "errors": "", "returncode": 0}
            ),
        )
        seen = {}

        def _fake_suggest(_c, _e, expected_behavior=""):
            seen["expected_behavior"] = expected_behavior
            return {
                "ok": True,
                "code": candidate,
                "syntax_valid": True,
                "verified": False,
                "status": "suggested_unverified",
                "preserved_original": False,
                "error": "",
                "contract_status": "explicit_user_contract",
                "semantic_change": True,
                "ambiguous": False,
                "rationale": "Matches explicit user contract to return 0.0 on empty list.",
            }

        def _fake_gen(code, **kwargs):
            seen["gen_code"] = code
            seen["gen_kwargs"] = kwargs
            return "def test_empty():\n    assert average([]) == 0.0\n"

        monkeypatch.setattr(pipeline, "suggest_fix", _fake_suggest)
        monkeypatch.setattr(pipeline, "generate_tests", _fake_gen)
        monkeypatch.setattr(
            pipeline,
            "run_tests",
            lambda _c, _t, **_kw: {"status": "success", "output": "2 passed", "errors": "", "returncode": 0, "summary": {"passed": 2, "failed": 0, "skipped": 0, "errors": 0, "generated_tests": 2}},
        )

        report = pipeline.run_pipeline(
            code_input=original,
            expected_behavior="Return 0.0 on empty list",
        )
        assert report.status == "success"
        assert seen["expected_behavior"] == "Return 0.0 on empty list"
        assert seen["gen_code"] == candidate
        assert seen["gen_kwargs"]["expected_behavior"] == "Return 0.0 on empty list"
        assert "explicit user contract" in seen["gen_kwargs"]["fix_rationale"].lower()
        assert report.fix_verification["suggested"] is True
        assert report.fix_verification["executed"] is True
        assert report.fix_verification["verified"] is True
        assert report.fix_verification["status"] == "verified_by_execution"
        assert report.fixed_code == candidate
        assert report.final_code == candidate

    def test_general_text_prompt_not_promoted_as_explicit_empty_list_contract(self, monkeypatch):
        original = "def average(nums):\n    return sum(nums) / len(nums)\n"
        candidate = "def average(nums):\n    if not nums:\n        return 0.0\n    return sum(nums) / len(nums)\n"
        monkeypatch.setattr(
            pipeline,
            "generate_code_with_metadata",
            lambda _prompt: CodeSynthesisResult(ok=True, raw_output=original, extracted_code=original, validated_code=original),
        )
        monkeypatch.setattr(pipeline, "dependency_summary", lambda _c: {"missing_modules": [], "notes": []})
        monkeypatch.setattr(pipeline, "run_full_analysis", lambda _c, dep_report=None: _clean_analysis())
        monkeypatch.setattr(pipeline, "explain_bug_details", lambda _c, _e: {"explanation": "Division by zero", "latency_ms": 10, "model": "groq-mock"})
        monkeypatch.setattr(
            pipeline,
            "run_code_safely",
            lambda code, **_kw: (
                {"status": "runtime_error", "output": "", "errors": "ZeroDivisionError", "returncode": 1}
                if code == original
                else {"status": "success", "output": "0.0", "errors": "", "returncode": 0}
            ),
        )

        seen: Dict[str, Any] = {}

        def _fake_suggest(code, error, expected_behavior=""):
            seen["expected_behavior"] = expected_behavior
            contract = pipeline.has_explicit_boundary_contract(expected_behavior)
            return {
                "ok": True,
                "code": candidate,
                "syntax_valid": True,
                "verified": False,
                "status": "suggested_unverified",
                "preserved_original": False,
                "error": "",
                "contract_status": "explicit_user_contract" if contract else "ambiguous_semantic_change",
                "semantic_change": not contract,
                "ambiguous": not contract,
                "rationale": "Silent fallback return on empty list." if not contract else "Matches contract.",
            }

        def _fake_gen(_code, **kwargs):
            seen["gen_kwargs"] = kwargs
            return "def test_ok():\n    assert True\n"

        monkeypatch.setattr(pipeline, "suggest_fix", _fake_suggest)
        monkeypatch.setattr(pipeline, "generate_tests", _fake_gen)
        monkeypatch.setattr(
            pipeline,
            "run_tests",
            lambda _c, _t, **_kw: {"status": "success", "output": "1 passed", "errors": "", "returncode": 0, "summary": {"passed": 1, "failed": 0, "skipped": 0, "errors": 0, "generated_tests": 1}},
        )

        report = pipeline.run_pipeline(text_prompt="calculate average")
        assert seen["expected_behavior"] == ""
        assert "expected_behavior" not in seen["gen_kwargs"]
        assert report.fix_verification["ambiguous"] is True
        assert report.fix_verification["verified"] is False
        assert report.fix_verification["contract_status"] == "ambiguous_semantic_change"
        assert report.fix_verification["status"] == "executed_ambiguous_unverified"
        assert report.status == "partial_success"
        assert report.final_code == original
