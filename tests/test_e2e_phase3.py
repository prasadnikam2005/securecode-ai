from __future__ import annotations

import subprocess
from typing import Any, Dict

import pytest
from streamlit.testing.v1 import AppTest

from modules import llm_core, pipeline, static_analysis
from utils import sandbox
from utils.dependency_policy import DependencyMode


def _ui_payload(
    *,
    status: str,
    input_mode: str = "code_input",
    notes: list[str] | None = None,
    fixed_code: str = "",
    final_code: str = "x = 1\n",
    bug_explanation: str = "",
    exec_output: str | None = "ok",
    exec_errors: str | None = None,
    verified: bool = False,
    fix_status: str = "not_needed",
    suggested_code: str = "",
) -> Dict[str, Any]:
    return {
        "meta": {"input_mode": input_mode, "status": status, "notes": notes or []},
        "code": {
            "original_input": "x = 1",
            "generated_code": "x = 1\n",
            "fixed_code": fixed_code,
            "final_code": final_code,
            "generated_tests": "def test_x(): assert True\n",
        },
        "llm": {
            "generation": {"ok": True, "content": "x = 1\n", "error": "", "latency_ms": 10, "model": "mock"},
            "debug": {"ok": bool(bug_explanation), "content": bug_explanation, "error": "", "latency_ms": 5, "model": "mock"},
            "bug_explanation": bug_explanation,
            "fix_verification": {
                "attempted": fix_status != "not_needed",
                "suggested": bool(suggested_code),
                "verified": verified,
                "status": fix_status,
                "suggested_code": suggested_code,
            },
        },
        "analysis": {
            "summary": {
                "total_static_issues": 0,
                "bandit_issues": 0,
                "semgrep_findings": 0,
                "pylint_issues": 0,
                "pylint_score": 10.0,
                "pytest_passed": 1 if status == "success" else 0,
                "pytest_failed": 0,
                "pytest_skipped": 0,
                "pytest_errors": 0,
                "dependency_missing_count": 0,
                "analysis_status": "success",
            },
            "bandit": "No issues found.",
            "pylint": "No code-quality issues found.",
            "semgrep": "No issues found.",
            "dependencies": {"missing_modules": []},
            "dependency_decision": {"mode": "fallback", "dependencies_ready": True},
            "missing_modules": [],
            "install_command": "",
        },
        "execution": {
            "status": "success" if status == "success" else "failed",
            "output": exec_output,
            "errors": exec_errors,
            "returncode": 0 if status == "success" else 1,
            "details": {"status": status, "output": exec_output, "errors": exec_errors},
        },
        "pytest": {
            "output": "1 passed" if status == "success" else "0 passed",
            "errors": None,
            "details": {"status": status},
        },
    }


class TestPhase3PipelineRegressions:
    def test_strict_dependency_policy_not_bypassed_by_style_auto_fix(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fix_called = {"count": 0}
        monkeypatch.setattr(
            pipeline,
            "run_full_analysis",
            lambda _code, dep_report=None: {
                "dependencies": dep_report,
                "bandit": {"status": "success", "output": "clean", "issues": [], "summary": {"issues_total": 0}},
                "pylint": {"status": "success", "output": "W0611 unused import", "messages": [{"line": 1, "rule": "W0611", "severity": "MEDIUM", "message": "unused"}], "environment_messages": [], "summary": {"code_message_count": 1, "score": 5.0}},
                "semgrep": {"status": "success", "output": "clean", "findings": [], "summary": {"findings_total": 0}},
                "summary": {"analysis_status": "success", "bandit_issues": 0, "semgrep_findings": 0, "pylint_issues": 1},
            },
        )
        monkeypatch.setattr(
            pipeline,
            "fix_code_with_metadata",
            lambda *_a, **_kw: fix_called.__setitem__("count", 1),
        )
        monkeypatch.setattr(
            pipeline,
            "run_code_safely",
            lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("Sandbox execution must not run")),
        )

        report = pipeline.run_pipeline(
            code_input="import nonexistent_pkg_e2e_test\nprint(1)\n",
            dependency_mode=DependencyMode.STRICT,
        )
        assert report.status == "dependency_blocked"
        assert fix_called["count"] == 0

    def test_invalid_syntax_halts_pipeline_without_success_or_auto_fix(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fix_called = {"count": 0}
        monkeypatch.setattr(
            pipeline,
            "run_full_analysis",
            lambda _code, dep_report=None: {
                "dependencies": dep_report,
                "bandit": {"status": "error", "output": "syntax error", "issues": [], "summary": {}},
                "pylint": {"status": "success", "output": "E0001 syntax-error", "messages": [{"line": 1, "rule": "E0001", "severity": "HIGH", "message": "syntax-error"}], "environment_messages": [], "summary": {"code_message_count": 1}},
                "semgrep": {"status": "success", "output": "clean", "findings": [], "summary": {"findings_total": 0}},
                "summary": {"analysis_status": "partial", "bandit_issues": 0, "semgrep_findings": 0, "pylint_issues": 1},
            },
        )
        monkeypatch.setattr(
            pipeline,
            "fix_code_with_metadata",
            lambda *_a, **_kw: fix_called.__setitem__("count", 1),
        )

        report = pipeline.run_pipeline(code_input="def broken(:\n    return 1\n")
        assert report.status == "error"
        assert "syntaxerror" in str(report.execution.get("errors", "")).lower()
        assert report.pytest["status"] == "skipped"
        assert fix_called["count"] == 0


class TestPhase3StreamlitUISessionAndTabs:
    def test_all_six_tabs_render_and_no_stale_session_state_across_runs(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        responses = iter(
            [
                _ui_payload(
                    status="success",
                    fixed_code="def run(): return 42\n",
                    final_code="def run(): return 42\n",
                    bug_explanation="RUN1_ONLY_EXPLANATION",
                    exec_output="RUN1_STDOUT_42",
                    verified=True,
                    fix_status="verified_by_execution",
                ),
                _ui_payload(
                    status="execution_failed",
                    fixed_code="",
                    final_code="def run(): return 1 / 0\n",
                    bug_explanation="RUN2_ONLY_ZERO_DIVISION",
                    exec_output=None,
                    exec_errors="ZeroDivisionError",
                    verified=False,
                    fix_status="suggested_failed_execution",
                    suggested_code="def run(): return 0\n",
                ),
            ]
        )
        monkeypatch.setattr(pipeline, "run_pipeline_as_dict", lambda **_kw: next(responses))

        at = AppTest.from_file("app.py").run()
        at.sidebar.radio[0].set_value("Paste Code").run()
        at.text_area[0].set_value("def run(): return 42\n").run()
        at.button[0].click().run()

        assert not at.exception
        assert [tab.label for tab in at.tabs] == [
            "Code & Fixes",
            "Static Analysis",
            "Dependencies & Policy",
            "Dynamic Execution",
            "Pytest Results",
            "Debugger & Verification",
        ]
        assert len(at.success) >= 1
        assert at.session_state["last_report"]["meta"]["status"] == "success"

        # Successive Run 2 replaces Run 1 cleanly without stale success/explanation state
        at.text_area[0].set_value("def run(): return 1 / 0\n").run()
        at.button[0].click().run()

        assert not at.exception
        assert at.session_state["last_report"]["meta"]["status"] == "execution_failed"
        assert len(at.error) >= 1
        assert not any("completed" in s.value.lower() for s in at.success)
        all_markdown = "\n".join(m.value for m in at.markdown)
        assert "RUN2_ONLY_ZERO_DIVISION" in all_markdown
        assert "RUN1_ONLY_EXPLANATION" not in all_markdown

        # Switching mode and submitting empty prompt clears stale last_report
        at.sidebar.radio[0].set_value("Text Prompt").run()
        at.button[0].click().run()
        assert "last_report" not in at.session_state
        assert any("please enter a prompt" in w.value.lower() for w in at.warning)


class TestPhase3FailureHandling:
    def test_docker_unavailable_fails_closed_without_host_fallback(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(sandbox.shutil, "which", lambda _name: None)
        monkeypatch.setattr(
            subprocess,
            "run",
            lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("Host subprocess fallback forbidden")),
        )
        monkeypatch.setattr(
            pipeline,
            "run_full_analysis",
            lambda _c, dep_report=None: {
                "dependencies": dep_report,
                "bandit": {"status": "success", "output": "clean", "issues": [], "summary": {"issues_total": 0}},
                "pylint": {"status": "success", "output": "clean", "messages": [], "environment_messages": [], "summary": {"code_message_count": 0, "score": 10.0}},
                "semgrep": {"status": "success", "output": "clean", "findings": [], "summary": {"findings_total": 0}},
                "summary": {"analysis_status": "success", "bandit_issues": 0, "semgrep_findings": 0, "pylint_issues": 0},
            },
        )

        report = pipeline.run_pipeline(code_input="print('hello')\n")
        assert report.status == "sandbox_unavailable"
        assert "docker" in str(report.execution.get("errors", "")).lower()
        assert report.pytest["status"] == "skipped"

    def test_groq_unavailable_produces_secret_safe_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        secret = "gsk_super_secret_phase3_999999"
        monkeypatch.setenv("GROQ_API_KEY", secret)

        class _BoomAuth(Exception):
            status_code = 401

        monkeypatch.setattr(
            llm_core,
            "_build_client",
            lambda timeout=30.0: (_ for _ in ()).throw(_BoomAuth(f"Auth failed with Bearer {secret}")),
        )

        report = pipeline.run_pipeline(text_prompt="write a function to hash data")
        assert report.status == "error"
        assert not report.llm_generation.ok
        assert secret not in report.llm_generation.error
        assert "gsk_" not in report.llm_generation.error
        assert all(secret not in n for n in report.notes)

    def test_static_analyzers_all_unavailable_reports_static_analysis_failed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            static_analysis,
            "run_bandit",
            lambda _c: {"status": "error", "output": "Bandit missing", "issues": [], "summary": {}},
        )
        monkeypatch.setattr(
            static_analysis,
            "run_pylint",
            lambda _c, missing_modules=None: {"status": "error", "output": "Pylint missing", "messages": [], "environment_messages": [], "summary": {}},
        )
        monkeypatch.setattr(
            static_analysis,
            "run_semgrep",
            lambda _c: {"status": "skipped", "output": "Semgrep missing", "findings": [], "summary": {}},
        )
        monkeypatch.setattr(
            pipeline,
            "run_code_safely",
            lambda _c, timeout=10: {"status": "success", "output": "ok", "errors": None, "returncode": 0},
        )
        monkeypatch.setattr(pipeline, "generate_tests", lambda _c: "def test_ok(): assert True\n")
        monkeypatch.setattr(
            pipeline,
            "run_tests",
            lambda _c, _t, timeout=30: {"status": "success", "output": "1 passed", "errors": None, "summary": {"passed": 1, "failed": 0, "skipped": 0, "errors": 0, "generated_tests": 1}},
        )

        report = pipeline.run_pipeline(code_input="x = 1\n")
        assert report.status == "static_analysis_failed"
