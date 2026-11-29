from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any, Dict, List

import pytest

from modules import static_analysis as sa


class TestPylintClassification:
    def test_short_module_names_do_not_filter_legitimate_findings(self) -> None:
        raw_output = "\n".join(
            [
                "target.py:1:0: W0611 (unused-import): Unused import requests",
                "target.py:4:4: W0612 (unused-variable): Unused variable 'position'",
                "target.py:6:0: E1101 (no-member): Instance of 'Radio' has no 'domain' member",
                "target.py:8:0: C0103 (invalid-name): Constant name 'db_host' doesn't conform to UPPER_CASE",
                "target.py:2:0: E0401 (import-error): Unable to import 'ai'",
                "Your code has been rated at 5.00/10",
            ]
        )
        classified = sa._classify_pylint_lines(
            raw_output,
            missing_modules=["os", "io", "re", "ai", "db"],
        )
        code_msgs = classified["code_messages"]
        env_msgs = classified["environment_messages"]

        rules = [msg["rule"] for msg in code_msgs]
        assert rules == ["W0611", "W0612", "E1101", "C0103"]
        assert len(env_msgs) == 1
        assert "E0401" in env_msgs[0]

    def test_multiple_distinct_findings_on_same_line_are_retained(self) -> None:
        raw_output = "\n".join(
            [
                "target.py:5:4: C0103 (invalid-name): Variable name 'a' doesn't conform to snake_case",
                "target.py:5:10: C0103 (invalid-name): Variable name 'b' doesn't conform to snake_case",
                "target.py:5:4: W0612 (unused-variable): Unused variable 'a'",
                "target.py:5:4: W0612 (unused-variable): Unused variable 'a'",  # exact duplicate
            ]
        )
        classified = sa._classify_pylint_lines(raw_output, missing_modules=[])
        code_msgs = classified["code_messages"]
        assert len(code_msgs) == 3
        assert [(m["line"], m["column"], m["rule"]) for m in code_msgs] == [
            (5, 4, "C0103"),
            (5, 10, "C0103"),
            (5, 4, "W0612"),
        ]


class TestBanditReliability:
    def test_bandit_valid_json_clean_and_with_issues(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            sa,
            "_run_command",
            lambda *_args, **_kwargs: {
                "ok": True,
                "returncode": 0,
                "stdout": json.dumps({"results": [], "metrics": {"_totals": {}}}),
                "stderr": "",
            },
        )
        clean = sa.run_bandit("x = 1\n")
        assert clean["status"] == "success"
        assert clean["issues"] == []
        assert clean["summary"]["issues_total"] == 0

        monkeypatch.setattr(
            sa,
            "_run_command",
            lambda *_args, **_kwargs: {
                "ok": True,
                "returncode": 1,
                "stdout": json.dumps(
                    {
                        "results": [
                            {
                                "test_id": "B307",
                                "issue_text": "Use of eval",
                                "issue_severity": "MEDIUM",
                                "issue_confidence": "HIGH",
                                "line_number": 1,
                                "col_offset": 0,
                                "more_info": "https://bandit.readthedocs.io/",
                            }
                        ],
                        "metrics": {"_totals": {"SEVERITY.MEDIUM": 1}},
                    }
                ),
                "stderr": "",
            },
        )
        found = sa.run_bandit("eval('1')\n")
        assert found["status"] == "success"
        assert len(found["issues"]) == 1
        assert found["issues"][0]["rule_id"] == "B307"
        assert found["issues"][0]["line"] == 1
        assert found["summary"]["issues_total"] == 1

    def test_bandit_malformed_json_does_not_report_success(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            sa,
            "_run_command",
            lambda *_args, **_kwargs: {
                "ok": True,
                "returncode": 0,
                "stdout": "{not valid json",
                "stderr": "warning trace",
            },
        )
        res = sa.run_bandit("x = 1\n")
        assert res["status"] == "error"
        assert "invalid json" in res["output"].lower()
        assert "warning trace" in res["output"].lower()
        assert res["issues"] == []

    def test_bandit_execution_failure_returns_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            sa,
            "_run_command",
            lambda *_args, **_kwargs: {
                "ok": True,
                "returncode": 2,
                "stdout": "",
                "stderr": "bandit: error: unrecognized arguments",
            },
        )
        res = sa.run_bandit("x = 1\n")
        assert res["status"] == "error"
        assert "unrecognized arguments" in res["output"].lower()


class TestSemgrepReliability:
    def test_semgrep_uses_temp_py_file_and_offline_config(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured: Dict[str, Any] = {}
        monkeypatch.setattr(sa.shutil, "which", lambda _name: "/usr/bin/semgrep")

        def fake_run(cmd: List[str], **_kwargs: Any) -> Dict[str, Any]:
            captured["cmd"] = list(cmd)
            target_path = Path(cmd[-1])
            assert target_path.suffix == ".py"
            assert target_path.exists()
            assert "eval(" in target_path.read_text(encoding="utf-8")
            return {
                "ok": True,
                "returncode": 0,
                "stdout": json.dumps(
                    {
                        "results": [
                            {
                                "check_id": "python.security.avoid-eval",
                                "start": {"line": 1, "col": 1},
                                "extra": {"message": "Avoid eval", "severity": "ERROR"},
                            }
                        ],
                        "errors": [],
                    }
                ),
                "stderr": "",
            }

        monkeypatch.setattr(sa, "_run_command", fake_run)

        res = sa.run_semgrep("eval('1')\n")
        assert res["status"] == "success"
        assert res["summary"]["findings_total"] == 1
        assert res["findings"][0]["rule_id"] == "python.security.avoid-eval"
        assert res["findings"][0]["severity"] == "ERROR"
        assert "--config=auto" not in captured["cmd"]
        assert "--metrics=off" in captured["cmd"]
        assert "-" not in captured["cmd"]

    def test_semgrep_unavailable_returns_skipped_not_success(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(sa.shutil, "which", lambda _name: None)
        res = sa.run_semgrep("x = 1\n")
        assert res["status"] == "skipped"
        assert res["findings"] == []

    def test_semgrep_timeout_and_malformed_json_return_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(sa.shutil, "which", lambda _name: "/usr/bin/semgrep")
        monkeypatch.setattr(
            sa,
            "_run_command",
            lambda *_args, **_kwargs: {
                "ok": False,
                "returncode": -1,
                "stdout": "",
                "stderr": "Command timed out after 30 seconds.",
            },
        )
        timed_out = sa.run_semgrep("x = 1\n")
        assert timed_out["status"] == "error"
        assert "timed out" in timed_out["output"].lower()

        monkeypatch.setattr(
            sa,
            "_run_command",
            lambda *_args, **_kwargs: {
                "ok": True,
                "returncode": 0,
                "stdout": "{broken",
                "stderr": "",
            },
        )
        bad_json = sa.run_semgrep("x = 1\n")
        assert bad_json["status"] == "error"
        assert "invalid json" in bad_json["output"].lower()


class TestSubprocessEnvAndFullAnalysis:
    def test_sanitized_subprocess_environment_excludes_secrets(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("GROQ_API_KEY", "gsk_super_secret_token")
        monkeypatch.setenv("PYTHONPATH", "/tmp/evil")
        monkeypatch.setenv("PYTHONSTARTUP", "/tmp/evil_startup.py")

        captured_env: Dict[str, str] = {}

        def fake_subprocess_run(*_args: Any, **kwargs: Any) -> subprocess.CompletedProcess[str]:
            captured_env.update(kwargs.get("env") or {})
            assert kwargs.get("shell") is False
            return subprocess.CompletedProcess(["tool"], 0, stdout='{"results": []}', stderr="")

        monkeypatch.setattr(sa.subprocess, "run", fake_subprocess_run)

        sa._run_command(["bandit", "--version"])
        assert "GROQ_API_KEY" not in captured_env
        assert "PYTHONPATH" not in captured_env
        assert "PYTHONSTARTUP" not in captured_env
        assert captured_env.get("PYTHONIOENCODING") == "utf-8"

    def test_empty_and_syntax_invalid_source_handling(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert sa.run_bandit("   ")["status"] == "error"
        assert sa.run_pylint("")["status"] == "error"
        assert sa.run_semgrep("")["status"] == "error"

        monkeypatch.setattr(
            sa,
            "run_bandit",
            lambda _code: {"status": "error", "output": "syntax error", "issues": [], "summary": {}},
        )
        monkeypatch.setattr(
            sa,
            "run_pylint",
            lambda _code, missing_modules=None: {
                "status": "success",
                "output": "target.py:1:0: E0001 (syntax-error): Parsing failed",
                "messages": [{"line": 1, "column": 0, "rule": "E0001", "severity": "HIGH", "message": "Parsing failed"}],
                "environment_messages": [],
                "summary": {"score": 0.0, "code_message_count": 1},
            },
        )
        monkeypatch.setattr(
            sa,
            "run_semgrep",
            lambda _code: {"status": "skipped", "output": "Semgrep unavailable", "findings": [], "summary": {}},
        )
        full = sa.run_full_analysis("def broken(:\n")
        assert full["dependencies"]["syntax_error"] is not None
        assert full["summary"]["analysis_status"] == "partial"
        assert full["summary"]["tool_statuses"] == {
            "bandit": "error",
            "pylint": "success",
            "semgrep": "skipped",
        }

    def test_full_analysis_avoids_duplicate_dep_analysis_when_passed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        called = {"dep": 0}

        def fail_if_called(_code: str) -> Dict[str, Any]:
            called["dep"] += 1
            return {}

        monkeypatch.setattr(sa, "dependency_summary", fail_if_called)
        monkeypatch.setattr(
            sa,
            "run_bandit",
            lambda _c: {"status": "success", "output": "No issues found.", "issues": [], "summary": {"issues_total": 0}},
        )
        monkeypatch.setattr(
            sa,
            "run_pylint",
            lambda _c, missing_modules=None: {
                "status": "success",
                "output": "No code-quality issues found.",
                "messages": [],
                "environment_messages": [],
                "summary": {"score": 10.0, "code_message_count": 0},
            },
        )
        monkeypatch.setattr(
            sa,
            "run_semgrep",
            lambda _c: {"status": "success", "output": "No issues found.", "findings": [], "summary": {"findings_total": 0}},
        )

        precomputed = {"missing_modules": ["yaml"], "imported_modules": ["yaml"]}
        full = sa.run_full_analysis("import yaml\n", dep_report=precomputed)
        assert called["dep"] == 0
        assert full["dependencies"] is precomputed
        assert full["summary"]["analysis_status"] == "success"
        assert full["summary"]["total_static_issues"] == 0
