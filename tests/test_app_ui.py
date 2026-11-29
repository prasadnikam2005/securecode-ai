from __future__ import annotations

from typing import Any, Dict

import pytest
from streamlit.testing.v1 import AppTest

from modules import pipeline as pipeline_mod
from utils.dependency_policy import DependencyMode


def _sample_ui_report(
    *,
    input_mode: str = "code_input",
    status: str = "success",
    notes: list[str] | None = None,
    verified: bool = False,
    fix_status: str = "not_needed",
    suggested_code: str = "",
    exec_status: str = "success",
    exec_errors: str | None = None,
    pytest_errors: str | None = None,
    missing_modules: list[str] | None = None,
) -> Dict[str, Any]:
    return {
        "meta": {
            "input_mode": input_mode,
            "status": status,
            "notes": notes or [],
        },
        "code": {
            "original_input": "def f(): return 1",
            "generated_code": "def f():\n    return 1\n",
            "fixed_code": "def f():\n    return 2\n" if verified else "",
            "final_code": "def f():\n    return 2\n" if verified else "def f():\n    return 1\n",
            "generated_tests": "import target\ndef test_f(): assert target.f() == 1\n",
        },
        "llm": {
            "generation": {"ok": True, "content": "code", "error": "", "latency_ms": 12, "model": "groq-mock"},
            "debug": {"ok": bool(exec_errors), "content": "Root cause", "error": "", "latency_ms": 8, "model": "groq-mock"},
            "bug_explanation": "ZeroDivisionError explained." if exec_errors else "",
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
                "pytest_failed": 1 if status == "test_failed" else 0,
                "pytest_skipped": 0,
                "pytest_errors": 0,
                "dependency_missing_count": len(missing_modules or []),
                "analysis_status": "success",
            },
            "bandit": "No issues found.",
            "pylint": "No code-quality issues found.",
            "semgrep": "No issues found.",
            "dependencies": {"missing_modules": missing_modules or []},
            "dependency_decision": {"mode": "fallback", "dependencies_ready": not bool(missing_modules)},
            "missing_modules": missing_modules or [],
            "install_command": f"pip install {' '.join(missing_modules)}" if missing_modules else "",
        },
        "execution": {
            "status": exec_status,
            "output": "ok" if exec_status == "success" else None,
            "errors": exec_errors,
            "returncode": 0 if exec_status == "success" else 1,
            "details": {"status": exec_status, "errors": exec_errors},
        },
        "pytest": {
            "output": "1 passed" if status == "success" else "0 passed",
            "errors": pytest_errors,
            "details": {"status": status},
        },
    }


class TestStreamlitAppUI:
    def test_initial_render_exposes_three_modes_and_policy(self) -> None:
        at = AppTest.from_file("app.py").run()
        assert not at.exception
        assert list(at.sidebar.radio[0].options) == ["Text Prompt", "Paste Code", "Image Upload"]
        assert list(at.sidebar.selectbox[0].options) == ["fallback", "strict"]

    def test_successful_pipeline_shows_success_and_all_sections(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured_kwargs: Dict[str, Any] = {}

        def fake_pipeline(**kwargs: Any) -> Dict[str, Any]:
            captured_kwargs.update(kwargs)
            return _sample_ui_report(status="success", verified=True, fix_status="verified_by_execution")

        monkeypatch.setattr(pipeline_mod, "run_pipeline_as_dict", fake_pipeline)

        at = AppTest.from_file("app.py").run()
        at.sidebar.radio[0].set_value("Paste Code").run()
        at.sidebar.selectbox[0].set_value("strict").run()
        at.text_area[0].set_value("def f():\n    return 1\n").run()
        at.button[0].click().run()

        assert not at.exception
        assert captured_kwargs["dependency_mode"] == DependencyMode.STRICT
        assert any("all security, execution, and test checks passed" in s.value.lower() for s in at.success)
        assert not at.error

    @pytest.mark.parametrize(
        ("status", "notes", "exec_errors", "expected_hint_substr"),
        [
            (
                "sandbox_unavailable",
                ["Docker daemon is not available."],
                "Docker daemon is not available.",
                "docker",
            ),
            (
                "error",
                ["Code generation failed: GROQ_API_KEY is missing."],
                None,
                "groq_api_key",
            ),
            (
                "execution_failed",
                ["Proposed runtime fix did not pass sandbox re-execution."],
                "ZeroDivisionError",
                "",
            ),
            (
                "timeout",
                ["Execution timed out."],
                "timed out after 10 seconds",
                "timeout",
            ),
            (
                "execution_failed",
                ["Positional indentation could not be reconstructed confidently; verify indentation manually."],
                None,
                "ocr formatting warning",
            ),
            (
                "test_failed",
                [],
                None,
                "",
            ),
        ],
    )
    def test_failed_stages_show_error_never_success(
        self,
        monkeypatch: pytest.MonkeyPatch,
        status: str,
        notes: list[str],
        exec_errors: str | None,
        expected_hint_substr: str,
    ) -> None:
        report = _sample_ui_report(
            status=status,
            notes=notes,
            exec_status="failed" if status == "execution_failed" else status,
            exec_errors=exec_errors,
            verified=False,
            fix_status="suggested_failed_execution" if status == "execution_failed" else "not_needed",
            suggested_code="def f(): return 0\n" if status == "execution_failed" else "",
        )
        monkeypatch.setattr(pipeline_mod, "run_pipeline_as_dict", lambda **_kw: report)

        at = AppTest.from_file("app.py").run()
        at.sidebar.radio[0].set_value("Paste Code").run()
        at.text_area[0].set_value("print(1)\n").run()
        at.button[0].click().run()

        assert not at.exception
        assert len(at.error) >= 1
        assert not any("completed" in s.value.lower() for s in at.success)
        if expected_hint_substr:
            all_warnings = " ".join(w.value.lower() for w in at.warning)
            assert expected_hint_substr in all_warnings

    def test_dependency_blocked_and_unverified_fix_warnings_visible(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        report = _sample_ui_report(
            status="dependency_blocked",
            notes=["Missing dependencies detected: PyYAML"],
            missing_modules=["yaml"],
            verified=False,
            fix_status="suggested_unverified",
            suggested_code="def alt(): pass\n",
        )
        monkeypatch.setattr(pipeline_mod, "run_pipeline_as_dict", lambda **_kw: report)

        at = AppTest.from_file("app.py").run()
        at.sidebar.radio[0].set_value("Paste Code").run()
        at.text_area[0].set_value("import yaml\n").run()
        at.button[0].click().run()

        assert not at.exception
        assert not at.success
        assert any("code was not executed" in w.value.lower() for w in at.warning)
        assert any("not ready under policy" in w.value.lower() for w in at.warning)
        assert any("not verified by sandbox execution" in w.value.lower() for w in at.warning)
        assert any("missing modules detected" in e.value.lower() for e in at.error)

    @pytest.mark.parametrize(
        ("status", "expected_level", "expected_substr"),
        [
            ("success", "success", "passed"),
            ("partial_success", "warning", "unverified"),
            ("dependency_blocked", "warning", "not executed"),
            ("sandbox_unavailable", "error", "not executed"),
            ("static_analysis_failed", "error", "static analysis failed"),
            ("execution_failed", "error", "runtime error"),
            ("test_failed", "error", "pytest checks failed"),
            ("timeout", "error", "timed out"),
            ("empty", "info", "nothing was executed"),
            ("error", "error", "could not complete"),
        ],
    )
    def test_every_pipeline_status_maps_honestly_without_false_green(
        self,
        monkeypatch: pytest.MonkeyPatch,
        status: str,
        expected_level: str,
        expected_substr: str,
    ) -> None:
        report = _sample_ui_report(
            status=status,
            exec_status="success" if status in {"success", "test_failed"} else status,
        )
        monkeypatch.setattr(pipeline_mod, "run_pipeline_as_dict", lambda **_kw: report)

        at = AppTest.from_file("app.py").run()
        at.sidebar.radio[0].set_value("Paste Code").run()
        at.text_area[0].set_value("print(1)\n").run()
        at.button[0].click().run()

        assert not at.exception
        if status != "success":
            assert not at.success
        buckets = {
            "success": at.success,
            "warning": at.warning,
            "error": at.error,
            "info": at.info,
        }
        messages = " ".join(elem.value.lower() for elem in buckets[expected_level])
        assert expected_substr in messages

    def test_failed_tests_with_passing_execution_cannot_show_success(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        report = _sample_ui_report(
            status="test_failed",
            exec_status="success",
            verified=False,
            fix_status="executed_failed_tests",
            suggested_code="def avg(xs):\n    if not xs:\n        return 0.0\n    return sum(xs)/len(xs)\n",
            pytest_errors="1 failed",
        )
        monkeypatch.setattr(pipeline_mod, "run_pipeline_as_dict", lambda **_kw: report)

        at = AppTest.from_file("app.py").run()
        at.sidebar.radio[0].set_value("Paste Code").run()
        at.text_area[0].set_value("def avg(xs): return sum(xs)/len(xs)\n").run()
        at.button[0].click().run()

        assert not at.exception
        assert not at.success
        assert any("pytest checks failed" in e.value.lower() for e in at.error)
        all_info = " ".join(i.value.lower() for i in at.info)
        assert "failed pytest verification" in all_info
        assert "not verified" in all_info

    def test_executed_ambiguous_fix_labeled_unverified_and_not_green(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        report = _sample_ui_report(
            status="partial_success",
            exec_status="success",
            verified=False,
            fix_status="executed_ambiguous_unverified",
            suggested_code="def avg(xs):\n    return 0.0 if not xs else sum(xs)/len(xs)\n",
        )
        monkeypatch.setattr(pipeline_mod, "run_pipeline_as_dict", lambda **_kw: report)

        at = AppTest.from_file("app.py").run()
        at.sidebar.radio[0].set_value("Paste Code").run()
        at.text_area[0].set_value("def avg(xs): return sum(xs)/len(xs)\n").run()
        at.button[0].click().run()

        assert not at.exception
        assert not at.success
        all_info = " ".join(i.value.lower() for i in at.info)
        assert "ambiguous" in all_info
        assert "unverified" in all_info

    def test_mode_switch_and_pipeline_exception_clear_stale_report_and_warnings(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        first_report = _sample_ui_report(
            status="execution_failed",
            exec_status="failed",
            exec_errors="ZeroDivisionError: division by zero",
            notes=["RUN1_STALE_WARNING"],
        )

        call_count = {"n": 0}

        def fake_pipeline(**_kw: Any) -> Dict[str, Any]:
            call_count["n"] += 1
            if call_count["n"] == 1:
                return first_report
            raise RuntimeError("Traceback (most recent call last):\n  File 'C:\\Users\\alice\\app.py'\ngsk_secret_token_xyz123 BOOM")

        monkeypatch.setattr(pipeline_mod, "run_pipeline_as_dict", fake_pipeline)

        at = AppTest.from_file("app.py").run()
        at.sidebar.radio[0].set_value("Paste Code").run()
        at.text_area[0].set_value("x = 1 / 0\n").run()
        at.button[0].click().run()
        assert "last_report" in at.session_state
        assert any("zerodivisionerror" in w.value.lower() for w in at.warning)

        # Switching to Image Upload clears stale Paste Code report/warnings
        at.sidebar.radio[0].set_value("Image Upload").run()
        assert "last_report" not in at.session_state
        assert not at.error
        assert not any("zerodivisionerror" in w.value.lower() for w in at.warning)

        # Rerun with unexpected pipeline exception clears stale state and redacts secret/path
        at.sidebar.radio[0].set_value("Paste Code").run()
        at.text_area[0].set_value("print(1)\n").run()
        at.button[0].click().run()
        assert "last_report" not in at.session_state
        all_text = " ".join(e.value for e in at.error) + " ".join(c.value for c in at.code)
        assert "gsk_secret_token_xyz123" not in all_text
        assert "alice" not in all_text
        assert "BOOM" in all_text

    def test_llm_error_separated_from_execution_and_secrets_redacted(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        secret = "gsk_live_secret_value_778899"
        monkeypatch.setenv("GROQ_API_KEY", secret)
        report = _sample_ui_report(
            input_mode="text_prompt",
            status="error",
            exec_status="skipped",
            exec_errors=None,
            notes=[f"Rate limit 429 from C:\\Users\\devuser\\repo with key {secret}"],
        )
        report["llm"]["generation"] = {
            "ok": False,
            "content": "",
            "error": f"429 rate limit exceeded for key {secret}",
            "latency_ms": 20,
            "model": "mock",
        }
        report["execution"]["returncode"] = -1
        monkeypatch.setattr(pipeline_mod, "run_pipeline_as_dict", lambda **_kw: report)

        at = AppTest.from_file("app.py").run()
        at.text_area[0].set_value("build calculator").run()
        at.button[0].click().run()

        assert not at.exception
        assert not at.success
        all_rendered = " ".join(
            [e.value for e in at.error]
            + [w.value for w in at.warning]
            + [i.value for i in at.info]
            + [m.value for m in at.markdown]
            + [c.value for c in at.code]
            + [j.value for j in at.json]
        )
        assert secret not in all_rendered
        assert "devuser" not in all_rendered
        assert "code was not executed" in all_rendered.lower()
        assert "not a code execution failure" in all_rendered.lower()

    def test_stack_trace_hidden_from_default_summary_and_reruns_do_not_duplicate(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        tb = (
            "Traceback (most recent call last):\n"
            "  File \"/home/runner/work/app.py\", line 12, in <module>\n"
            "    1 / 0\n"
            "ZeroDivisionError: division by zero"
        )
        report = _sample_ui_report(
            status="execution_failed",
            exec_status="failed",
            exec_errors=tb,
            verified=False,
            fix_status="suggested_unverified",
            suggested_code="x = 0\n",
        )
        monkeypatch.setattr(pipeline_mod, "run_pipeline_as_dict", lambda **_kw: report)

        at = AppTest.from_file("app.py").run()
        at.sidebar.radio[0].set_value("Paste Code").run()
        at.text_area[0].set_value("1 / 0\n").run()
        at.button[0].click().run()

        assert not at.exception
        # Summary error headline shown without full multi-line traceback text inside default error alerts
        err_values = [e.value for e in at.error]
        assert not any("Traceback (most recent call last)" in v for v in err_values)
        assert any("ZeroDivisionError" in w.value or "ZeroDivisionError" in v for w in at.warning for v in err_values)

        # Rerun another widget interaction (changing selectbox) does not duplicate tabs or banners
        at.sidebar.selectbox[0].set_value("strict").run()
        assert len(at.tabs) == 6
        assert len(at.error) == 2  # banner error + concise error summary in Tab 4
