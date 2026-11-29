from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Tuple

import pytest

from modules import test_generator as tg
from modules.llm_core import LLMResponse


class TestTestGenerationExtractionAndSyntax:
    def test_unclosed_code_fence_preserves_last_line(self) -> None:
        raw = "```python\nimport target\n\ndef test_ok():\n    assert target.add(1, 2) == 3"
        extracted = tg.strip_markdown(raw)
        assert extracted.endswith("assert target.add(1, 2) == 3")

    def test_multiple_fences_extracts_valid_python_tests(self) -> None:
        raw = (
            "Run pytest:\n```bash\npytest -q\n```\n"
            "Tests:\n```python\nimport target\n\ndef test_ok():\n    assert target.add(1, 1) == 2\n```"
        )
        extracted = tg.strip_markdown(raw)
        assert "pytest -q" not in extracted
        assert "def test_ok():" in extracted

    def test_generate_tests_rejects_invalid_syntax_and_empty_output(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            tg,
            "call_llm",
            lambda **_kw: LLMResponse(ok=True, content="def test_broken(:\n    assert True"),
        )
        with pytest.raises(RuntimeError, match="syntax"):
            tg.generate_tests("def add(a, b): return a + b")

        monkeypatch.setattr(
            tg,
            "call_llm",
            lambda **_kw: LLMResponse(ok=True, content="```python\n```"),
        )
        with pytest.raises(RuntimeError, match="no usable"):
            tg.generate_tests("def add(a, b): return a + b")


class TestPytestExecutionAndPermissions:
    def test_run_tests_rejects_invalid_test_syntax_without_calling_sandbox(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        called = {"sandbox": 0}
        monkeypatch.setattr(tg, "run_in_sandbox", lambda **_kw: called.__setitem__("sandbox", 1))

        res = tg.run_tests("def f(): return 1", "def test_bad(:\n    pass")
        assert res["status"] == "error"
        assert "syntax" in str(res["errors"]).lower()
        assert called["sandbox"] == 0

    def test_collection_error_is_never_reported_as_success(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            tg,
            "run_in_sandbox",
            lambda **_kw: {
                "status": "failed",
                "output": "ERROR collecting test_target.py\n1 error in 0.03s",
                "errors": None,
                "returncode": 2,
            },
        )
        res = tg.run_tests("def f(): return 1", "import target\ndef test_x(): assert True")
        assert res["status"] == "error"
        assert res["summary"]["errors"] == 1  # type: ignore[index]

    def test_mixed_passed_failed_skipped_counts(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            tg,
            "run_in_sandbox",
            lambda **_kw: {
                "status": "failed",
                "output": "2 passed, 1 failed, 1 skipped in 0.12s",
                "errors": None,
                "returncode": 1,
            },
        )
        tests = (
            "import target\n"
            "def test_a(): assert True\n"
            "def test_b(): assert True\n"
            "def test_c(): assert False\n"
            "def test_d(): pass\n"
        )
        res = tg.run_tests("def f(): return 1", tests)
        assert res["status"] == "failed"
        assert res["summary"] == {
            "passed": 2,
            "failed": 1,
            "skipped": 1,
            "errors": 0,
            "generated_tests": 4,
        }

    def test_timeout_and_sandbox_unavailable(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            tg,
            "run_in_sandbox",
            lambda **_kw: {
                "status": "timeout",
                "output": None,
                "errors": "Execution timed out after 30 seconds.",
                "returncode": -1,
            },
        )
        timed_out = tg.run_tests("def f(): pass", "def test_t(): assert True")
        assert timed_out["status"] == "timeout"

        monkeypatch.setattr(
            tg,
            "run_in_sandbox",
            lambda **_kw: {
                "status": "error",
                "output": None,
                "errors": "Docker daemon is not available.",
                "returncode": -1,
            },
        )
        unavail = tg.run_tests("def f(): pass", "def test_t(): assert True")
        assert unavail["status"] == "error"
        assert "docker" in str(unavail["errors"]).lower()

    def test_reports_unavailable_test_dependencies_without_installing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        called = {"sandbox": 0}
        monkeypatch.setattr(tg, "run_in_sandbox", lambda **_kw: called.__setitem__("sandbox", 1))

        res = tg.run_tests(
            "def f(): return 1",
            "import nonexistent_pkg_abc123\ndef test_x(): assert True",
        )
        assert res["status"] == "error"
        assert "nonexistent_pkg_abc123" in str(res["errors"])
        assert "disabled" in str(res["errors"]).lower()
        assert called["sandbox"] == 0

    def test_posix_temp_project_permissions_and_cleanup_on_exception(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        project_dir = tmp_path / "temp_proj"
        project_dir.mkdir()
        chmod_calls: List[Tuple[Path, int]] = []
        chown_calls: List[Tuple[Path, int, int]] = []
        real_chmod = os.chmod

        class _OsProxy:
            def __getattr__(self, item: str) -> Any:
                overrides = {
                    "name": "posix",
                    "getuid": lambda: 0,
                    "chmod": lambda p, m: (chmod_calls.append((Path(p), m)), real_chmod(p, m)),
                    "chown": lambda p, u, g: chown_calls.append((Path(p), u, g)),
                }
                if item in overrides:
                    return overrides[item]
                return getattr(os, item)

        monkeypatch.setattr(tg, "os", _OsProxy())
        monkeypatch.setattr(tempfile, "mkdtemp", lambda prefix="": str(project_dir))
        monkeypatch.setattr(
            tg,
            "run_in_sandbox",
            lambda **_kw: (_ for _ in ()).throw(RuntimeError("sandbox boom")),
        )

        res = tg.run_tests("def f(): return 1", "import target\ndef test_ok(): assert target.f() == 1")
        assert res["status"] == "error"
        assert "sandbox boom" in str(res["errors"])
        assert not project_dir.exists()
        assert all((mode & 0o077) == 0 for _p, mode in chmod_calls)
        assert len(chown_calls) == 3
        assert all(u == 65534 and g == 65534 for _p, u, g in chown_calls)

    def test_never_falls_back_to_host_subprocess(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import subprocess as host_subprocess

        monkeypatch.setattr(
            host_subprocess,
            "run",
            lambda *_args, **_kw: (_ for _ in ()).throw(AssertionError("Host fallback forbidden")),
        )
        monkeypatch.setattr(
            tg,
            "run_in_sandbox",
            lambda **_kw: {
                "status": "error",
                "output": None,
                "errors": "Docker CLI is not available.",
                "returncode": -1,
            },
        )
        res = tg.run_tests("def f(): pass", "def test_ok(): assert True")
        assert res["status"] == "error"

    def test_generate_tests_includes_contract_and_fix_rationale_in_prompt(self, monkeypatch):
        captured = {}

        def _fake_call(**kwargs):
            captured["system"] = kwargs["system_prompt"]
            captured["user"] = kwargs["user_message"]
            return LLMResponse(
                ok=True,
                content=(
                    "```python\n"
                    "import pytest\n"
                    "from target import average\n\n"
                    "def test_average_normal():\n"
                    "    assert average([2, 4]) == 3.0\n\n"
                    "def test_average_empty():\n"
                    "    with pytest.raises(ValueError):\n"
                    "        average([])\n"
                    "```"
                ),
            )

        monkeypatch.setattr(tg, "call_llm", _fake_call)
        tests_src = tg.generate_tests(
            "def average(nums):\n    if not nums:\n        raise ValueError('empty')\n    return sum(nums) / len(nums)\n",
            expected_behavior="Raise ValueError when nums is empty.",
            fix_rationale="Added explicit empty-input guard.",
        )
        assert "def test_average_empty():" in tests_src
        assert '<untrusted_data label="expected_behavior">' in captured["user"]
        assert "Raise ValueError when nums is empty." in captured["user"]
        assert '<untrusted_data label="fix_rationale">' in captured["user"]
        assert "Added explicit empty-input guard." in captured["user"]
        assert "normal" in captured["user"].lower()
        assert "boundary" in captured["user"].lower()
        assert "error" in captured["user"].lower()
