from __future__ import annotations

import pytest

from modules import dynamic_analysis as da


class TestDynamicAnalysis:
    def test_successful_execution(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            da,
            "run_in_sandbox",
            lambda code, timeout=10: {
                "status": "success",
                "output": "hello",
                "errors": None,
                "returncode": 0,
            },
        )
        res = da.run_code_safely("print('hello')", timeout=5)
        assert res == {
            "status": "success",
            "output": "hello",
            "errors": None,
            "returncode": 0,
        }

    def test_nonzero_exit_propagated_and_never_converted_to_success(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            da,
            "run_in_sandbox",
            lambda **_kw: {
                "status": "failed",
                "output": "No output.",
                "errors": "ZeroDivisionError: division by zero",
                "returncode": 127,
            },
        )
        res = da.run_code_safely("raise SystemExit(127)")
        assert res["status"] == "failed"
        assert res["returncode"] == 127
        assert "ZeroDivisionError" in str(res["errors"])

        # Defensive normalization if status claims success despite non-zero returncode
        monkeypatch.setattr(
            da,
            "run_in_sandbox",
            lambda **_kw: {"status": "success", "output": "", "errors": None, "returncode": 2},
        )
        coerced = da.run_code_safely("import sys; sys.exit(2)")
        assert coerced["status"] == "failed"
        assert coerced["returncode"] == 2

    def test_timeout_and_docker_unavailable(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            da,
            "run_in_sandbox",
            lambda **_kw: {
                "status": "timeout",
                "output": None,
                "errors": "Execution timed out after 10 seconds.",
                "returncode": -1,
            },
        )
        timed_out = da.run_code_safely("while True: pass")
        assert timed_out["status"] == "timeout"
        assert timed_out["returncode"] == -1

        monkeypatch.setattr(
            da,
            "run_in_sandbox",
            lambda **_kw: {
                "status": "error",
                "output": None,
                "errors": "Docker daemon is not available.",
                "returncode": -1,
            },
        )
        unavail = da.run_code_safely("print(1)")
        assert unavail["status"] == "error"
        assert "docker" in str(unavail["errors"]).lower()

    def test_sandbox_exception_and_empty_outputs(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            da,
            "run_in_sandbox",
            lambda **_kw: (_ for _ in ()).throw(RuntimeError("unexpected crash")),
        )
        err = da.run_code_safely("print(1)")
        assert err["status"] == "error"
        assert err["returncode"] == -1
        assert "unexpected crash" in str(err["errors"])

        monkeypatch.setattr(
            da,
            "run_in_sandbox",
            lambda **_kw: {
                "status": "success",
                "output": "No output.",
                "errors": None,
                "returncode": 0,
            },
        )
        empty = da.run_code_safely("x = 1")
        assert empty["status"] == "success"
        assert empty["output"] == "No output."
        assert empty["errors"] is None
        assert empty["returncode"] == 0
