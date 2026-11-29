from __future__ import annotations

import builtins
import errno
import io
import math
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

import pytest

import utils.sandbox as sandbox_mod
from utils.sandbox import run_in_sandbox

_DOCKER_RUN_BOOLEAN_FLAGS = {
    "--rm",
    "--init",
    "--read-only",
    "--privileged",
    "-i",
    "--interactive",
    "-t",
    "--tty",
    "-d",
    "--detach",
    "--no-healthcheck",
    "--oom-kill-disable",
    "-P",
    "--publish-all",
    "--sig-proxy",
}


def _make_completed_process(
    args: List[str],
    returncode: int = 0,
    stdout: str = "",
    stderr: str = "",
) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(
        args=args,
        returncode=returncode,
        stdout=stdout,
        stderr=stderr,
    )


class _FakePipeStream:
    """
    Thread-safe chunked pipe mock simulating real OS pipe read/EOF behavior
    across concurrent reader threads and process termination.
    """

    def __init__(
        self,
        data: bytes,
        *,
        text_mode: bool = False,
        chunk_cap: int = 1024,
        on_read: Optional[Callable[[], None]] = None,
    ) -> None:
        self._data = data
        self._pos = 0
        self._text_mode = text_mode
        self._chunk_cap = chunk_cap
        self._on_read = on_read
        self._eof = False
        self._closed = False
        self._lock = threading.Lock()

    def mark_eof(self) -> None:
        with self._lock:
            self._eof = True

    def read(self, size: int = -1) -> Union[str, bytes]:
        if self._on_read is not None:
            self._on_read()

        with self._lock:
            if self._closed or self._eof or self._pos >= len(self._data):
                return "" if self._text_mode else b""
            if size is None or size < 0:
                end = len(self._data)
            else:
                end = min(len(self._data), self._pos + min(size, self._chunk_cap))
            chunk = self._data[self._pos : end]
            self._pos = end
            return chunk.decode("utf-8", errors="replace") if self._text_mode else chunk

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._eof = True


class _FakeDockerPopen:
    """Mock for subprocess.Popen supporting chunked binary/text streaming and kill/wait."""

    def __init__(
        self,
        cmd: List[str],
        *,
        returncode: int = 0,
        stdout_data: Union[str, bytes] = b"hello from container\n",
        stderr_data: Union[str, bytes] = b"",
        raise_on_wait: Optional[BaseException] = None,
        text_mode: bool = False,
        on_stdout_read: Optional[Callable[[], None]] = None,
        on_stderr_read: Optional[Callable[[], None]] = None,
    ) -> None:
        self.args = list(cmd)
        self._final_returncode = returncode
        self.returncode: Optional[int] = None
        self._raise_on_wait = raise_on_wait
        self._killed = False
        self.killed = False
        self.wait_calls: List[Optional[float]] = []
        self.reaped_after_kill = False

        raw_out = stdout_data.encode("utf-8") if isinstance(stdout_data, str) else stdout_data
        raw_err = stderr_data.encode("utf-8") if isinstance(stderr_data, str) else stderr_data

        self.stdout = _FakePipeStream(
            raw_out,
            text_mode=text_mode,
            on_read=on_stdout_read,
        )
        self.stderr = _FakePipeStream(
            raw_err,
            text_mode=text_mode,
            on_read=on_stderr_read,
        )

    def wait(self, timeout: Optional[float] = None) -> int:
        self.wait_calls.append(timeout)
        if self._killed:
            self.reaped_after_kill = True
            self.returncode = -9
            return self.returncode
        if self._raise_on_wait is not None:
            raise self._raise_on_wait
        self.returncode = self._final_returncode
        return self.returncode

    def communicate(
        self, input: Any = None, timeout: Optional[float] = None
    ) -> Tuple[Any, Any]:
        rc = self.wait(timeout=timeout)
        self.returncode = rc
        out = self.stdout.read(-1)
        err = self.stderr.read(-1)
        return out, err

    def poll(self) -> Optional[int]:
        return self.returncode

    def kill(self) -> None:
        self._killed = True
        self.killed = True
        self.stdout.mark_eof()
        self.stderr.mark_eof()

    def terminate(self) -> None:
        self.kill()


def _split_docker_run_args(cmd: List[str]) -> Tuple[List[str], Optional[str], List[str]]:
    """
    Split a `docker run` command into:
    (docker_option_tokens_before_image, image_name, container_command_tokens).

    Ensures container arguments (e.g. `python -m pytest`) are never parsed
    as Docker CLI flags.
    """
    if len(cmd) < 2 or cmd[1] != "run":
        return list(cmd), None, []

    options: List[str] = []
    idx = 2
    while idx < len(cmd):
        token = cmd[idx]
        if not token.startswith("-"):
            return options, token, cmd[idx + 1 :]

        options.append(token)
        if "=" not in token and token not in _DOCKER_RUN_BOOLEAN_FLAGS:
            if idx + 1 < len(cmd):
                options.append(cmd[idx + 1])
                idx += 2
                continue
        idx += 1

    return options, None, []


def _extract_flag_values(cmd: List[str], flag: str) -> List[str]:
    """Return values passed to a Docker option before the image name."""
    options, _image, _container_cmd = _split_docker_run_args(cmd)
    values: List[str] = []
    prefix = f"{flag}="
    idx = 0
    while idx < len(options):
        token = options[idx]
        if token.startswith(prefix):
            values.append(token[len(prefix) :])
            idx += 1
        elif token == flag and idx + 1 < len(options):
            values.append(options[idx + 1])
            idx += 2
        else:
            idx += 1
    return values


def _has_flag(cmd: List[str], flag: str) -> bool:
    options, _image, _container_cmd = _split_docker_run_args(cmd)
    return any(token == flag or token.startswith(f"{flag}=") for token in options)


def _parse_memory_bytes(spec: str) -> int:
    match = re.fullmatch(r"\s*(\d+)\s*([kmgt]?i?b?)?\s*", spec.lower())
    if not match:
        raise AssertionError(f"Invalid Docker memory/size specification: {spec!r}")
    amount = int(match.group(1))
    unit = match.group(2) or "b"
    multipliers = {
        "b": 1,
        "k": 1024,
        "kb": 1000,
        "kib": 1024,
        "m": 1024**2,
        "mb": 1000**2,
        "mib": 1024**2,
        "g": 1024**3,
        "gb": 1000**3,
        "gib": 1024**3,
        "t": 1024**4,
        "tb": 1000**4,
        "tib": 1024**4,
    }
    if unit not in multipliers:
        raise AssertionError(f"Unsupported Docker size unit in {spec!r}")
    return amount * multipliers[unit]


def _parse_mount_spec(mount_spec: str) -> Tuple[Path, str, bool]:
    """
    Parse a Docker bind mount specification (`-v` or `--mount`) into:
    (host_source_path, container_target_path, is_writable).
    """
    if ":" in mount_spec and not mount_spec.startswith("type="):
        match = re.match(r"^(.+?):(/[^:]+)(?::(ro|rw))?$", mount_spec)
        if not match:
            raise AssertionError(f"Unexpected -v/--volume mount format: {mount_spec!r}")
        host_path = Path(match.group(1))
        target_path = match.group(2)
        mode = (match.group(3) or "rw").lower()
        return host_path, target_path, mode != "ro"

    source_path: Optional[Path] = None
    target_path: Optional[str] = None
    is_writable = True
    for part in mount_spec.split(","):
        item = part.strip()
        if item.startswith(("source=", "src=")):
            source_path = Path(item.split("=", 1)[1])
        elif item.startswith(("target=", "dst=", "destination=")):
            target_path = item.split("=", 1)[1]
        elif item in {"ro", "readonly", "readonly=true", "readonly=1"}:
            is_writable = False

    if source_path is None or target_path is None:
        raise AssertionError(f"Could not parse --mount spec: {mount_spec!r}")
    return source_path, target_path, is_writable


def _parse_tmpfs_spec(tmpfs_spec: str) -> Tuple[str, Dict[str, str]]:
    """Parse `--tmpfs /path:opt1,opt2=val` into `(target_path, options_dict)`."""
    if ":" in tmpfs_spec:
        target, opts_raw = tmpfs_spec.split(":", 1)
    else:
        target, opts_raw = tmpfs_spec, ""
    opts: Dict[str, str] = {}
    for item in opts_raw.split(","):
        cleaned = item.strip()
        if not cleaned:
            continue
        if "=" in cleaned:
            k, v = cleaned.split("=", 1)
            opts[k.lower()] = v.lower()
        else:
            opts[cleaned.lower()] = "true"
    return target, opts


def _extract_host_mount_dir(mount_spec: str) -> Path:
    host_path, _target_path, _is_writable = _parse_mount_spec(mount_spec)
    return host_path


def _make_docker_spy(
    *,
    daemon_ok: bool = True,
    image_ok: bool = True,
    raise_on_info: Optional[BaseException] = None,
    raise_on_inspect: Optional[BaseException] = None,
    run_returncode: int = 0,
    run_stdout: Union[str, bytes] = "hello from container\n",
    run_stderr: Union[str, bytes] = "",
    raise_on_run: Optional[BaseException] = None,
    raise_on_rm: Optional[BaseException] = None,
    on_run: Optional[Callable[[List[str], Dict[str, Any]], None]] = None,
    on_rm: Optional[Callable[[List[str]], None]] = None,
    on_stdout_read: Optional[Callable[[], None]] = None,
    on_stderr_read: Optional[Callable[[], None]] = None,
) -> Tuple[
    List[Dict[str, Any]],
    Callable[..., subprocess.CompletedProcess[str]],
    Callable[..., _FakeDockerPopen],
]:
    calls: List[Dict[str, Any]] = []

    def _validate_common(cmd: List[str], kwargs: Dict[str, Any]) -> Tuple[str, str]:
        assert not kwargs.get("shell", False), (
            f"subprocess must never use shell=True: cmd={cmd!r}, kwargs={kwargs!r}"
        )
        calls.append({"cmd": list(cmd), "kwargs": dict(kwargs)})
        if not cmd:
            return "", ""
        exe = Path(cmd[0]).name.lower()
        if exe not in {"docker", "docker.exe"}:
            raise AssertionError(
                f"Forbidden non-Docker host subprocess execution attempted: {cmd!r}"
            )
        sub = cmd[1] if len(cmd) > 1 else ""
        if sub == "pull":
            raise AssertionError(f"Forbidden 'docker pull' attempted: {cmd!r}")
        return exe, sub

    def fake_run(cmd: List[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        exe, sub = _validate_common(cmd, kwargs)
        if not exe:
            return _make_completed_process(cmd, returncode=1, stderr="empty command")

        if sub in {"info", "version"}:
            if raise_on_info is not None:
                raise raise_on_info
            if daemon_ok:
                return _make_completed_process(cmd, returncode=0, stdout="27.0.0")
            return _make_completed_process(
                cmd,
                returncode=1,
                stderr="Cannot connect to the Docker daemon.",
            )

        if (sub == "image" and len(cmd) > 2 and cmd[2] == "inspect") or sub == "inspect":
            if raise_on_inspect is not None:
                raise raise_on_inspect
            if image_ok:
                return _make_completed_process(cmd, returncode=0, stdout="[]")
            return _make_completed_process(
                cmd,
                returncode=1,
                stderr="Error: No such image",
            )

        if sub == "run":
            if on_run is not None:
                on_run(list(cmd), dict(kwargs))
            if raise_on_run is not None:
                raise raise_on_run
            out_str = run_stdout.decode("utf-8", errors="replace") if isinstance(run_stdout, bytes) else run_stdout
            err_str = run_stderr.decode("utf-8", errors="replace") if isinstance(run_stderr, bytes) else run_stderr
            return _make_completed_process(
                cmd,
                returncode=run_returncode,
                stdout=out_str,
                stderr=err_str,
            )

        if sub == "rm":
            if on_rm is not None:
                on_rm(list(cmd))
            if raise_on_rm is not None:
                raise raise_on_rm
            return _make_completed_process(cmd, returncode=0, stdout="")

        raise AssertionError(f"Forbidden unexpected Docker subcommand attempted: {cmd!r}")

    def fake_popen(cmd: List[str], **kwargs: Any) -> _FakeDockerPopen:
        _exe, sub = _validate_common(cmd, kwargs)
        if sub != "run":
            raise AssertionError(f"Unexpected Popen command: {cmd!r}")

        if on_run is not None:
            on_run(list(cmd), dict(kwargs))

        if raise_on_run is not None and not isinstance(raise_on_run, subprocess.TimeoutExpired):
            raise raise_on_run

        proc = _FakeDockerPopen(
            cmd,
            returncode=run_returncode,
            stdout_data=run_stdout,
            stderr_data=run_stderr,
            raise_on_wait=raise_on_run if isinstance(raise_on_run, subprocess.TimeoutExpired) else None,
            text_mode=bool(kwargs.get("text") or kwargs.get("universal_newlines")),
            on_stdout_read=on_stdout_read,
            on_stderr_read=on_stderr_read,
        )
        calls[-1]["popen"] = proc
        return proc

    return calls, fake_run, fake_popen


def _patch_docker(
    monkeypatch: pytest.MonkeyPatch,
    fake_run: Callable[..., Any],
    fake_popen: Optional[Callable[..., Any]] = None,
    *,
    which_result: Optional[str] = "docker",
) -> None:
    monkeypatch.setattr(
        shutil,
        "which",
        lambda name: which_result if which_result and "docker" in name else None,
    )
    monkeypatch.setattr(subprocess, "run", fake_run)
    if fake_popen is not None:
        monkeypatch.setattr(subprocess, "Popen", fake_popen)


def _find_docker_run_calls(calls: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [
        entry
        for entry in calls
        if len(entry["cmd"]) >= 2
        and Path(entry["cmd"][0]).name.lower() in {"docker", "docker.exe"}
        and entry["cmd"][1] == "run"
    ]


def _find_docker_run_call(calls: List[Dict[str, Any]]) -> Dict[str, Any]:
    run_calls = _find_docker_run_calls(calls)
    if not run_calls:
        raise AssertionError(f"Expected a 'docker run' call, observed calls: {calls!r}")
    return run_calls[0]


def _assert_no_host_python_calls(calls: List[Dict[str, Any]]) -> None:
    for entry in calls:
        cmd = entry["cmd"]
        assert cmd, "Empty command recorded"
        exe = Path(cmd[0]).name.lower()
        assert exe in {"docker", "docker.exe"}, f"Unexpected host command executed: {cmd!r}"


def _assert_all_calls_shell_false(calls: List[Dict[str, Any]]) -> None:
    for entry in calls:
        assert not entry["kwargs"].get("shell", False), (
            f"subprocess must never use shell=True: {entry!r}"
        )


class TestInputValidation:
    def test_rejects_empty_inputs(self) -> None:
        result = run_in_sandbox(code="", command=None, timeout=10, working_dir=None)
        assert result["status"] == "error"
        assert result["output"] is None
        assert result["returncode"] == -1
        assert result["errors"]

    @pytest.mark.parametrize("bad_timeout", [0, -1, -10])
    def test_rejects_invalid_timeout(self, bad_timeout: int) -> None:
        result = run_in_sandbox(code="print(1)", timeout=bad_timeout)
        assert result["status"] == "error"
        assert result["output"] is None
        assert result["returncode"] == -1
        assert result["errors"]

    def test_rejects_nonexistent_working_dir(self, tmp_path: Path) -> None:
        missing = tmp_path / "does_not_exist"
        result = run_in_sandbox(command=["python", "-m", "pytest"], working_dir=str(missing))
        assert result["status"] == "error"
        assert result["output"] is None
        assert result["returncode"] == -1
        assert result["errors"]

    def test_rejects_working_dir_without_command(self, tmp_path: Path) -> None:
        ws = tmp_path / "empty_cmd_ws"
        ws.mkdir()
        result = run_in_sandbox(code="", command=None, working_dir=str(ws))
        assert result["status"] == "error"
        assert result["output"] is None
        assert result["returncode"] == -1
        assert result["errors"]


class TestFailClosedDockerAvailability:
    def test_docker_binary_unavailable_rejects_execution(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls: List[Dict[str, Any]] = []

        def fake_run(cmd: List[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
            calls.append({"cmd": list(cmd), "kwargs": dict(kwargs)})
            raise FileNotFoundError("docker not found")

        def fake_popen(cmd: List[str], **kwargs: Any) -> Any:
            calls.append({"cmd": list(cmd), "kwargs": dict(kwargs)})
            raise FileNotFoundError("docker not found")

        _patch_docker(monkeypatch, fake_run, fake_popen, which_result=None)

        result = run_in_sandbox(code="print('should not run')")

        assert result["status"] == "error"
        assert result["output"] is None
        assert result["returncode"] == -1
        assert result["errors"]
        assert "docker" in str(result["errors"]).lower()
        _assert_no_host_python_calls(calls)
        _assert_all_calls_shell_false(calls)

    def test_docker_daemon_unavailable_rejects_execution(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls, fake_run, fake_popen = _make_docker_spy(daemon_ok=False)
        _patch_docker(monkeypatch, fake_run, fake_popen)

        result = run_in_sandbox(code="print('should not run')")

        assert result["status"] == "error"
        assert result["output"] is None
        assert result["returncode"] == -1
        assert result["errors"]
        _assert_no_host_python_calls(calls)
        _assert_all_calls_shell_false(calls)
        assert not _find_docker_run_calls(calls)

    @pytest.mark.parametrize(
        "preflight_exc",
        [
            subprocess.TimeoutExpired(cmd="docker info", timeout=5),
            OSError("pipe unreachable"),
        ],
    )
    def test_docker_info_exception_or_timeout_fails_closed(
        self, monkeypatch: pytest.MonkeyPatch, preflight_exc: BaseException
    ) -> None:
        calls, fake_run, fake_popen = _make_docker_spy(raise_on_info=preflight_exc)
        _patch_docker(monkeypatch, fake_run, fake_popen)

        result = run_in_sandbox(code="print('should not run')")

        assert result["status"] == "error"
        assert result["output"] is None
        assert result["returncode"] == -1
        assert result["errors"]
        _assert_no_host_python_calls(calls)
        assert not _find_docker_run_calls(calls)

    def test_sandbox_image_unavailable_rejects_execution(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls, fake_run, fake_popen = _make_docker_spy(daemon_ok=True, image_ok=False)
        _patch_docker(monkeypatch, fake_run, fake_popen)

        result = run_in_sandbox(code="print('should not run')")

        assert result["status"] == "error"
        assert result["output"] is None
        assert result["returncode"] == -1
        assert result["errors"]
        _assert_no_host_python_calls(calls)
        assert not _find_docker_run_calls(calls)

    @pytest.mark.parametrize(
        "inspect_exc",
        [
            subprocess.TimeoutExpired(cmd="docker image inspect", timeout=5),
            OSError("daemon vanished"),
        ],
    )
    def test_image_inspect_exception_or_timeout_fails_closed(
        self, monkeypatch: pytest.MonkeyPatch, inspect_exc: BaseException
    ) -> None:
        calls, fake_run, fake_popen = _make_docker_spy(raise_on_inspect=inspect_exc)
        _patch_docker(monkeypatch, fake_run, fake_popen)

        result = run_in_sandbox(code="print('should not run')")

        assert result["status"] == "error"
        assert result["output"] is None
        assert result["returncode"] == -1
        assert result["errors"]
        _assert_no_host_python_calls(calls)
        assert not _find_docker_run_calls(calls)

    def test_no_host_subprocess_fallback_ever(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for which_val, daemon_ok in [(None, False), ("docker", False)]:
            calls, fake_run, fake_popen = _make_docker_spy(daemon_ok=daemon_ok, image_ok=False)
            _patch_docker(monkeypatch, fake_run, fake_popen, which_result=which_val)

            result = run_in_sandbox(
                command=[sys.executable, "-m", "pytest", "-q"],
                timeout=5,
            )

            assert result["status"] == "error"
            assert result["output"] is None
            assert result["returncode"] == -1
            _assert_no_host_python_calls(calls)
            assert not _find_docker_run_calls(calls)


class TestContainerSecurityControls:
    def test_secrets_stripped_from_all_docker_subprocess_calls_and_container_args(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sensitive_vars = {
            "GROQ_API_KEY": "gsk_secret_do_not_leak",
            "AWS_SECRET_ACCESS_KEY": "aws_secret_do_not_leak",
            "OPENAI_API_KEY": "sk-secret-do-not-leak",
            "GITHUB_TOKEN": "ghp_secret_do_not_leak",
            "PYTHONPATH": "/malicious/host/path",
            "PYTHONSTARTUP": "/malicious/startup.py",
            "CUSTOM_UNRELATED_SECRET": "arbitrary_host_secret_value",
        }
        for key, val in sensitive_vars.items():
            monkeypatch.setenv(key, val)

        calls, fake_run, fake_popen = _make_docker_spy(
            raise_on_run=subprocess.TimeoutExpired(cmd="docker run", timeout=2)
        )
        _patch_docker(monkeypatch, fake_run, fake_popen)

        result = run_in_sandbox(code="import os; print(os.environ.get('GROQ_API_KEY'))", timeout=2)
        assert result["status"] == "timeout"

        run_cmd = _find_docker_run_call(calls)["cmd"]
        env_flags = _extract_flag_values(run_cmd, "-e") + _extract_flag_values(run_cmd, "--env")
        joined_cmd = " ".join(run_cmd)
        assert not _has_flag(run_cmd, "--env-file")

        for key, secret_val in sensitive_vars.items():
            assert secret_val not in joined_cmd
            assert not any(key in item for item in env_flags)

        assert len(calls) >= 3, "Expected preflight, run, and timeout cleanup docker calls"
        _assert_all_calls_shell_false(calls)
        for entry in calls:
            sub_env = entry["kwargs"].get("env")
            assert sub_env is not None, (
                f"Every Docker subprocess call must pass an explicit sanitized env: {entry['cmd']!r}"
            )
            for key in sensitive_vars:
                assert key not in sub_env, f"{key} leaked into subprocess env for {entry['cmd']!r}"

    def test_non_root_uid_gid_and_privilege_hardening(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls, fake_run, fake_popen = _make_docker_spy()
        _patch_docker(monkeypatch, fake_run, fake_popen)

        run_in_sandbox(code="print('ok')")
        cmd = _find_docker_run_call(calls)["cmd"]

        user_vals = _extract_flag_values(cmd, "--user") + _extract_flag_values(cmd, "-u")
        assert user_vals, "Container must specify non-root --user"
        user_spec = user_vals[0].strip()
        parts = user_spec.split(":")
        assert 1 <= len(parts) <= 2
        for part in parts:
            cleaned = part.strip()
            assert cleaned, f"Empty UID/GID component in --user={user_spec!r}"
            assert cleaned.lower() != "root", f"Root user/group forbidden: {user_spec!r}"
            numeric_candidate = cleaned.lstrip("+")
            if numeric_candidate.isdigit():
                assert int(numeric_candidate) > 0, f"UID/GID 0 forbidden: {user_spec!r}"

        cap_drops = [v.upper() for v in _extract_flag_values(cmd, "--cap-drop")]
        assert "ALL" in cap_drops, "Container must drop all Linux capabilities (--cap-drop=ALL)"

        sec_opts = _extract_flag_values(cmd, "--security-opt")
        assert any("no-new-privileges" in opt for opt in sec_opts)

    def test_no_dangerous_flags_or_host_namespaces(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls, fake_run, fake_popen = _make_docker_spy()
        _patch_docker(monkeypatch, fake_run, fake_popen)

        run_in_sandbox(code="print('ok')")
        cmd = _find_docker_run_call(calls)["cmd"]

        assert not _has_flag(cmd, "--privileged")
        assert not _has_flag(cmd, "--cap-add")
        assert not _has_flag(cmd, "--device")

        for ns_flag in ("--pid", "--ipc", "--uts", "--network", "--net", "--userns", "--cgroupns"):
            vals = [v.lower() for v in _extract_flag_values(cmd, ns_flag)]
            assert "host" not in vals, f"Host namespace {ns_flag}=host is forbidden"

        sec_opts = [v.lower() for v in _extract_flag_values(cmd, "--security-opt")]
        assert not any("unconfined" in opt for opt in sec_opts)

        pull_vals = [v.lower() for v in _extract_flag_values(cmd, "--pull")]
        for val in pull_vals:
            assert val == "never", f"Implicit image pulling forbidden (--pull={val!r})"

    def test_network_disabled(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls, fake_run, fake_popen = _make_docker_spy()
        _patch_docker(monkeypatch, fake_run, fake_popen)

        run_in_sandbox(code="print('ok')")
        cmd = _find_docker_run_call(calls)["cmd"]

        net_vals = _extract_flag_values(cmd, "--network") + _extract_flag_values(cmd, "--net")
        assert "none" in net_vals, "Container must run with --network=none"

    def test_read_only_rootfs_ro_input_mount_and_bounded_tmpfs_workspace(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """
        Option A workspace quota:
        - Host directory is mounted read-only (no writable host bind mount).
        - Container /workspace is a bounded writable tmpfs with noexec,nosuid,nodev.
        - Container /tmp is a bounded tmpfs with noexec,nosuid,nodev.
        """
        calls, fake_run, fake_popen = _make_docker_spy()
        _patch_docker(monkeypatch, fake_run, fake_popen)

        workspace = tmp_path / "isolated ws"
        workspace.mkdir()

        run_in_sandbox(
            command=["python", "-m", "pytest", "-q"],
            working_dir=str(workspace),
        )
        cmd = _find_docker_run_call(calls)["cmd"]

        assert _has_flag(cmd, "--read-only"), "Container root filesystem must be read-only"

        mounts = (
            _extract_flag_values(cmd, "-v")
            + _extract_flag_values(cmd, "--volume")
            + _extract_flag_values(cmd, "--mount")
        )
        assert mounts, "Host workspace must be mounted read-only as input"
        assert len(mounts) == 1, f"Only the isolated input mount should exist, got: {mounts!r}"
        mount_spec = mounts[0]
        assert "docker.sock" not in mount_spec.lower()
        assert "dockerdesktoplinuxengine" not in mount_spec.lower()
        source_path, target_path, is_writable = _parse_mount_spec(mount_spec)
        assert source_path.resolve() == workspace.resolve()
        assert target_path == "/input"
        assert not is_writable, "Host bind mount must be read-only (:ro) so disk exhaustion is impossible"

        tmpfs_specs = _extract_flag_values(cmd, "--tmpfs")
        parsed_tmpfs = dict(_parse_tmpfs_spec(spec) for spec in tmpfs_specs)
        assert "/workspace" in parsed_tmpfs, "Bounded tmpfs must be mounted at /workspace"
        assert "/tmp" in parsed_tmpfs, "Bounded tmpfs must be mounted at /tmp"

        for mount_point in ("/workspace", "/tmp"):
            opts = parsed_tmpfs[mount_point]
            assert "noexec" in opts and "nosuid" in opts and "nodev" in opts, (
                f"{mount_point} tmpfs must enforce noexec,nosuid,nodev: {opts!r}"
            )
            assert "size" in opts and _parse_memory_bytes(opts["size"]) > 0, (
                f"{mount_point} tmpfs must enforce a positive size quota: {opts!r}"
            )
        assert "ro" not in parsed_tmpfs["/workspace"], "/workspace tmpfs must be writable"

        workdir_vals = _extract_flag_values(cmd, "--workdir") + _extract_flag_values(cmd, "-w")
        assert "/workspace" in workdir_vals

    def test_cpu_memory_swap_and_process_limits_with_dash_m_in_container_cmd(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """Also guards against '-m' in `python -m pytest` fooling Docker flag inspection."""
        calls, fake_run, fake_popen = _make_docker_spy()
        _patch_docker(monkeypatch, fake_run, fake_popen)

        ws = tmp_path / "limits_ws"
        ws.mkdir()

        run_in_sandbox(
            command=["python", "-m", "pytest", "-q"],
            working_dir=str(ws),
        )
        cmd = _find_docker_run_call(calls)["cmd"]

        memory_vals = _extract_flag_values(cmd, "--memory") + _extract_flag_values(cmd, "-m")
        swap_vals = _extract_flag_values(cmd, "--memory-swap")
        cpu_vals = _extract_flag_values(cmd, "--cpus")
        pids_vals = _extract_flag_values(cmd, "--pids-limit")

        assert memory_vals, "Container must enforce a --memory limit"
        mem_bytes = _parse_memory_bytes(memory_vals[0])
        assert mem_bytes > 0, "Memory limit must be strictly positive"

        assert swap_vals, "Container must enforce --memory-swap to prevent swap bypass"
        swap_bytes = _parse_memory_bytes(swap_vals[0])
        assert 0 < swap_bytes <= mem_bytes

        assert cpu_vals, "Container must enforce a --cpus limit"
        cpu_limit = float(cpu_vals[0])
        assert math.isfinite(cpu_limit) and cpu_limit > 0, (
            f"CPU limit must be finite and strictly positive, got {cpu_vals[0]!r}"
        )

        assert pids_vals, "Container must enforce a --pids-limit"
        assert int(pids_vals[0]) > 0


class TestExecutionLifecycleAndOutputs:
    def test_docker_command_construction_and_temp_dir_cleanup_for_code(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        observed_dirs: List[Path] = []
        observed_files: List[str] = []
        observed_code: Dict[str, str] = {}

        def inspect_mount(cmd: List[str], _kwargs: Dict[str, Any]) -> None:
            mounts = (
                _extract_flag_values(cmd, "-v")
                + _extract_flag_values(cmd, "--volume")
                + _extract_flag_values(cmd, "--mount")
            )
            assert len(mounts) == 1
            host_dir = _extract_host_mount_dir(mounts[0])
            observed_dirs.append(host_dir)
            observed_files.extend(p.name for p in host_dir.iterdir())
            main_py = host_dir / "main.py"
            if main_py.exists():
                observed_code["main.py"] = main_py.read_text(encoding="utf-8")

        calls, fake_run, fake_popen = _make_docker_spy(on_run=inspect_mount, run_stdout="42\n")
        _patch_docker(monkeypatch, fake_run, fake_popen)

        result = run_in_sandbox(code="print(42)", timeout=7)

        assert result["status"] == "success"
        assert result["output"] == "42"
        assert result["errors"] is None
        assert result["returncode"] == 0
        assert observed_code.get("main.py") == "print(42)"
        assert observed_files == ["main.py"], "Auto-created temp workspace must contain only main.py"
        assert observed_dirs and observed_dirs[0].resolve() != Path.cwd().resolve()
        assert not observed_dirs[0].exists(), "Auto-created temp directory must be deleted after run"

        run_call = _find_docker_run_call(calls)
        cmd = run_call["cmd"]
        assert _has_flag(cmd, "--rm")
        _opts, image, container_cmd = _split_docker_run_args(cmd)
        assert image
        assert container_cmd
        assert container_cmd[0] in {"python", "python3"}
        assert container_cmd[-2:] in (["python", "/workspace/main.py"], ["python3", "/workspace/main.py"])

    def test_docker_command_construction_for_pytest_preserves_caller_working_dir(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        calls, fake_run, fake_popen = _make_docker_spy(run_stdout="2 passed in 0.10s\n")
        _patch_docker(monkeypatch, fake_run, fake_popen)

        ws = tmp_path / "pytest_ws"
        ws.mkdir()
        (ws / "target.py").write_text("def add(a, b): return a + b\n", encoding="utf-8")
        (ws / "test_target.py").write_text(
            "import target\ndef test_add(): assert target.add(1, 2) == 3\n",
            encoding="utf-8",
        )

        result = run_in_sandbox(
            command=[sys.executable, "-m", "pytest", "-q"],
            timeout=15,
            working_dir=str(ws),
        )

        assert result["status"] == "success"
        assert result["output"] == "2 passed in 0.10s"
        assert result["returncode"] == 0
        assert ws.exists() and (ws / "target.py").exists() and (ws / "test_target.py").exists()

        cmd = _find_docker_run_call(calls)["cmd"]
        assert sys.executable not in cmd
        _opts, image, container_cmd = _split_docker_run_args(cmd)
        assert image
        assert container_cmd
        assert container_cmd[0] in {"python", "python3"}
        assert container_cmd[-4:] in (
            ["python", "-m", "pytest", "-q"],
            ["python3", "-m", "pytest", "-q"],
        )

    def test_nonzero_exit_code_and_stderr_handling(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        observed_dirs: List[Path] = []

        def capture_dir(cmd: List[str], _kwargs: Dict[str, Any]) -> None:
            mounts = (
                _extract_flag_values(cmd, "-v")
                + _extract_flag_values(cmd, "--volume")
                + _extract_flag_values(cmd, "--mount")
            )
            if mounts:
                observed_dirs.append(_extract_host_mount_dir(mounts[0]))

        calls, fake_run, fake_popen = _make_docker_spy(
            on_run=capture_dir,
            run_returncode=2,
            run_stdout="partial out\n",
            run_stderr="ZeroDivisionError: division by zero\n",
        )
        _patch_docker(monkeypatch, fake_run, fake_popen)

        result = run_in_sandbox(code="1 / 0")

        assert result["status"] == "failed"
        assert result["output"] == "partial out"
        assert result["errors"] == "ZeroDivisionError: division by zero"
        assert result["returncode"] == 2
        assert observed_dirs and not observed_dirs[0].exists(), (
            "Auto-created temp directory must be deleted after non-zero container exit"
        )
        _find_docker_run_call(calls)

    @pytest.mark.parametrize("exit_code", [126, 127])
    def test_user_exit_codes_126_and_127_not_misclassified_as_docker_error(
        self, monkeypatch: pytest.MonkeyPatch, exit_code: int
    ) -> None:
        _calls, fake_run, fake_popen = _make_docker_spy(
            run_returncode=exit_code,
            run_stdout="user program ran\n",
            run_stderr="",
        )
        _patch_docker(monkeypatch, fake_run, fake_popen)

        result = run_in_sandbox(code=f"import sys; print('user program ran'); sys.exit({exit_code})")

        assert result["status"] == "failed"
        assert result["output"] == "user program ran"
        assert result["returncode"] == exit_code

    @pytest.mark.parametrize(
        ("exit_code", "docker_stderr"),
        [
            (125, "docker: Error response from daemon: invalid mount config for type \"bind\"."),
            (126, "docker: Error response from daemon: OCI runtime exec failed: permission denied."),
            (127, "docker: Error response from daemon: OCI runtime create failed: executable file not found in $PATH."),
        ],
    )
    def test_docker_infra_exit_codes_with_diagnostics_return_error(
        self, monkeypatch: pytest.MonkeyPatch, exit_code: int, docker_stderr: str
    ) -> None:
        _calls, fake_run, fake_popen = _make_docker_spy(
            run_returncode=exit_code,
            run_stdout="",
            run_stderr=docker_stderr,
        )
        _patch_docker(monkeypatch, fake_run, fake_popen)

        result = run_in_sandbox(code="print('unreachable')")

        assert result["status"] == "error"
        assert result["returncode"] == exit_code
        assert "docker" in str(result["errors"]).lower()

    def test_empty_stdout_returns_no_output_marker(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _calls, fake_run, fake_popen = _make_docker_spy(run_returncode=0, run_stdout="", run_stderr="")
        _patch_docker(monkeypatch, fake_run, fake_popen)

        result = run_in_sandbox(code="x = 1")

        assert result["status"] == "success"
        assert result["output"] == "No output."
        assert result["errors"] is None
        assert result["returncode"] == 0

    @pytest.mark.parametrize(
        "rm_exc",
        [
            None,
            subprocess.TimeoutExpired(cmd="docker rm -f", timeout=5),
            OSError("rm failed"),
        ],
    )
    def test_timeout_triggers_forced_container_and_temp_dir_cleanup(
        self, monkeypatch: pytest.MonkeyPatch, rm_exc: Optional[BaseException]
    ) -> None:
        observed_dirs: List[Path] = []

        def capture_dir(cmd: List[str], _kwargs: Dict[str, Any]) -> None:
            mounts = (
                _extract_flag_values(cmd, "-v")
                + _extract_flag_values(cmd, "--volume")
                + _extract_flag_values(cmd, "--mount")
            )
            if mounts:
                observed_dirs.append(_extract_host_mount_dir(mounts[0]))

        calls, fake_run, fake_popen = _make_docker_spy(
            on_run=capture_dir,
            raise_on_run=subprocess.TimeoutExpired(cmd="docker run", timeout=3),
            raise_on_rm=rm_exc,
        )
        _patch_docker(monkeypatch, fake_run, fake_popen)

        result = run_in_sandbox(code="while True: pass", timeout=3)

        assert result["status"] == "timeout"
        assert result["output"] is None
        assert result["returncode"] == -1
        assert "3 seconds" in str(result["errors"])
        assert observed_dirs and not observed_dirs[0].exists()

        run_cmd = _find_docker_run_call(calls)["cmd"]
        container_names = _extract_flag_values(run_cmd, "--name")
        assert container_names, "Container must have an explicit --name for deterministic cleanup"

        rm_calls = [
            c["cmd"]
            for c in calls
            if len(c["cmd"]) >= 3
            and Path(c["cmd"][0]).name.lower() in {"docker", "docker.exe"}
            and c["cmd"][1] == "rm"
        ]
        assert rm_calls, "Timeout must trigger explicit container removal ('docker rm -f <name>')"
        assert any(container_names[0] in rc and ("-f" in rc or "--force" in rc) for rc in rm_calls)

    def test_container_name_uniqueness_across_runs(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls, fake_run, fake_popen = _make_docker_spy()
        _patch_docker(monkeypatch, fake_run, fake_popen)

        run_in_sandbox(code="print(1)")
        run_in_sandbox(code="print(2)")

        run_calls = _find_docker_run_calls(calls)
        assert len(run_calls) == 2
        names_1 = _extract_flag_values(run_calls[0]["cmd"], "--name")
        names_2 = _extract_flag_values(run_calls[1]["cmd"], "--name")
        assert names_1 and names_2
        assert names_1[0] != names_2[0]

    def test_unexpected_run_exception_cleans_up_container_and_temp_dir(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        observed_dirs: List[Path] = []

        def capture_dir(cmd: List[str], _kwargs: Dict[str, Any]) -> None:
            mounts = (
                _extract_flag_values(cmd, "-v")
                + _extract_flag_values(cmd, "--volume")
                + _extract_flag_values(cmd, "--mount")
            )
            if mounts:
                observed_dirs.append(_extract_host_mount_dir(mounts[0]))

        calls, fake_run, fake_popen = _make_docker_spy(
            on_run=capture_dir,
            raise_on_run=RuntimeError("unexpected docker error"),
            raise_on_rm=subprocess.TimeoutExpired(cmd="docker rm -f", timeout=5),
        )
        _patch_docker(monkeypatch, fake_run, fake_popen)

        result = run_in_sandbox(code="print(1)")

        assert result["status"] == "error"
        assert result["output"] is None
        assert result["returncode"] == -1
        assert "unexpected docker error" in str(result["errors"])
        assert observed_dirs and not observed_dirs[0].exists()

        run_cmd = _find_docker_run_call(calls)["cmd"]
        container_names = _extract_flag_values(run_cmd, "--name")
        assert container_names
        rm_calls = [
            c["cmd"]
            for c in calls
            if len(c["cmd"]) >= 3
            and Path(c["cmd"][0]).name.lower() in {"docker", "docker.exe"}
            and c["cmd"][1] == "rm"
        ]
        assert rm_calls, "Unexpected failure after docker run start must still attempt container cleanup"
        assert any(container_names[0] in rc and ("-f" in rc or "--force" in rc) for rc in rm_calls)


class TestBoundedOutputControls:
    @staticmethod
    def _max_output_bytes() -> int:
        return int(getattr(sandbox_mod, "DEFAULT_MAX_OUTPUT_BYTES", 65536))

    @pytest.mark.parametrize(
        "rm_exc",
        [
            None,
            subprocess.TimeoutExpired(cmd="docker rm -f", timeout=5),
            OSError("rm failed"),
        ],
    )
    def test_stdout_exceeding_max_terminates_and_cleans_up(
        self, monkeypatch: pytest.MonkeyPatch, rm_exc: Optional[BaseException]
    ) -> None:
        max_bytes = self._max_output_bytes()
        observed_dirs: List[Path] = []

        def capture_dir(cmd: List[str], _kwargs: Dict[str, Any]) -> None:
            mounts = (
                _extract_flag_values(cmd, "-v")
                + _extract_flag_values(cmd, "--volume")
                + _extract_flag_values(cmd, "--mount")
            )
            if mounts:
                observed_dirs.append(_extract_host_mount_dir(mounts[0]))

        calls, fake_run, fake_popen = _make_docker_spy(
            on_run=capture_dir,
            run_stdout="A" * (max_bytes + 8192),
            run_stderr="",
            raise_on_rm=rm_exc,
        )
        _patch_docker(monkeypatch, fake_run, fake_popen)

        result = run_in_sandbox(code="print('A' * 100000)")

        assert result["status"] in {"error", "failed"}
        assert result["returncode"] == -1
        assert result["output"]
        assert len(str(result["output"]).encode("utf-8")) <= max_bytes
        assert "truncat" in str(result["errors"]).lower() or "exceeded" in str(result["errors"]).lower()
        assert observed_dirs and not observed_dirs[0].exists()

        run_cmd = _find_docker_run_call(calls)["cmd"]
        container_names = _extract_flag_values(run_cmd, "--name")
        assert container_names
        rm_calls = [
            c["cmd"]
            for c in calls
            if len(c["cmd"]) >= 3
            and Path(c["cmd"][0]).name.lower() in {"docker", "docker.exe"}
            and c["cmd"][1] == "rm"
        ]
        assert rm_calls and any(
            container_names[0] in rc and ("-f" in rc or "--force" in rc) for rc in rm_calls
        )

    def test_stderr_exceeding_max_terminates_and_preserves_truncation_notice(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        max_bytes = self._max_output_bytes()
        observed_dirs: List[Path] = []

        def capture_dir(cmd: List[str], _kwargs: Dict[str, Any]) -> None:
            mounts = (
                _extract_flag_values(cmd, "-v")
                + _extract_flag_values(cmd, "--volume")
                + _extract_flag_values(cmd, "--mount")
            )
            if mounts:
                observed_dirs.append(_extract_host_mount_dir(mounts[0]))

        calls, fake_run, fake_popen = _make_docker_spy(
            on_run=capture_dir,
            run_stdout="",
            run_stderr="E" * (max_bytes + 8192),
        )
        _patch_docker(monkeypatch, fake_run, fake_popen)

        result = run_in_sandbox(code="import sys; sys.stderr.write('E' * 100000)")

        assert result["status"] in {"error", "failed"}
        assert result["returncode"] == -1
        err_text = str(result["errors"] or "")
        assert "E" in err_text
        assert "truncat" in err_text.lower() or "exceeded" in err_text.lower()
        assert len(err_text.encode("utf-8")) <= max_bytes + 512
        assert observed_dirs and not observed_dirs[0].exists()

        run_cmd = _find_docker_run_call(calls)["cmd"]
        container_names = _extract_flag_values(run_cmd, "--name")
        rm_calls = [
            c["cmd"]
            for c in calls
            if len(c["cmd"]) >= 3
            and Path(c["cmd"][0]).name.lower() in {"docker", "docker.exe"}
            and c["cmd"][1] == "rm"
        ]
        assert rm_calls and any(
            container_names[0] in rc and ("-f" in rc or "--force" in rc) for rc in rm_calls
        )

    def test_combined_stdout_and_stderr_exceeding_max_terminates(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        max_bytes = self._max_output_bytes()
        each_stream = (max_bytes // 2) + 4096
        observed_dirs: List[Path] = []

        def capture_dir(cmd: List[str], _kwargs: Dict[str, Any]) -> None:
            mounts = (
                _extract_flag_values(cmd, "-v")
                + _extract_flag_values(cmd, "--volume")
                + _extract_flag_values(cmd, "--mount")
            )
            if mounts:
                observed_dirs.append(_extract_host_mount_dir(mounts[0]))

        calls, fake_run, fake_popen = _make_docker_spy(
            on_run=capture_dir,
            run_stdout="O" * each_stream,
            run_stderr="X" * each_stream,
        )
        _patch_docker(monkeypatch, fake_run, fake_popen)

        result = run_in_sandbox(code="print('O'); import sys; sys.stderr.write('X')")

        assert result["status"] in {"error", "failed"}
        assert result["returncode"] == -1
        out_bytes = len(str(result["output"] or "").encode("utf-8"))
        err_bytes = len(str(result["errors"] or "").encode("utf-8"))
        assert out_bytes + err_bytes <= max_bytes + 512
        assert "truncat" in str(result["errors"]).lower() or "exceeded" in str(result["errors"]).lower()
        assert observed_dirs and not observed_dirs[0].exists()

        run_cmd = _find_docker_run_call(calls)["cmd"]
        container_names = _extract_flag_values(run_cmd, "--name")
        rm_calls = [
            c["cmd"]
            for c in calls
            if len(c["cmd"]) >= 3
            and Path(c["cmd"][0]).name.lower() in {"docker", "docker.exe"}
            and c["cmd"][1] == "rm"
        ]
        assert rm_calls and any(
            container_names[0] in rc and ("-f" in rc or "--force" in rc) for rc in rm_calls
        )

    def test_output_exactly_at_limit_succeeds_without_truncation(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        max_bytes = self._max_output_bytes()
        exact_payload = "B" * max_bytes

        calls, fake_run, fake_popen = _make_docker_spy(
            run_returncode=0,
            run_stdout=exact_payload,
            run_stderr="",
        )
        _patch_docker(monkeypatch, fake_run, fake_popen)

        result = run_in_sandbox(code="print('B' * limit)")

        assert result["status"] == "success"
        assert result["returncode"] == 0
        assert result["output"] == exact_payload
        assert result["errors"] is None
        rm_calls = [
            c["cmd"]
            for c in calls
            if len(c["cmd"]) >= 2
            and Path(c["cmd"][0]).name.lower() in {"docker", "docker.exe"}
            and c["cmd"][1] == "rm"
        ]
        assert not rm_calls, "Output exactly at limit must not trigger forced removal"

    def test_utf8_multibyte_boundary_truncation_does_not_crash(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        max_bytes = self._max_output_bytes()
        # 'é' is 2 bytes in UTF-8; prefix with 1 ASCII byte so max_bytes cuts mid-character.
        payload = "a" + ("é" * ((max_bytes // 2) + 128))

        calls, fake_run, fake_popen = _make_docker_spy(
            run_stdout=payload,
            run_stderr="",
        )
        _patch_docker(monkeypatch, fake_run, fake_popen)

        result = run_in_sandbox(code="print('utf8')")

        assert result["status"] in {"error", "failed"}
        assert result["returncode"] == -1
        assert result["output"] is not None
        assert len(str(result["output"]).encode("utf-8")) <= max_bytes + 3
        assert "truncat" in str(result["errors"]).lower() or "exceeded" in str(result["errors"]).lower()
        assert _find_docker_run_call(calls)

    def test_concurrent_stdout_and_stderr_piping_does_not_deadlock(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        stderr_started = threading.Event()
        stdout_waited_for_stderr = {"ok": False}

        def wait_for_stderr() -> None:
            if stderr_started.wait(timeout=0.5):
                stdout_waited_for_stderr["ok"] = True

        def signal_stderr() -> None:
            stderr_started.set()

        calls, fake_run, fake_popen = _make_docker_spy(
            run_stdout="out-chunk\n" * 4,
            run_stderr="err-chunk\n" * 4,
            on_stdout_read=wait_for_stderr,
            on_stderr_read=signal_stderr,
        )
        _patch_docker(monkeypatch, fake_run, fake_popen)

        result = run_in_sandbox(code="print('both')")

        assert result["status"] == "success"
        assert "out-chunk" in str(result["output"])
        assert "err-chunk" in str(result["errors"])
        assert stdout_waited_for_stderr["ok"], (
            "stdout and stderr pipes must be read concurrently via Popen threads"
        )
        assert _find_docker_run_call(calls)


def _extract_bootstrap_script(calls: List[Dict[str, Any]]) -> str:
    run_cmd = _find_docker_run_call(calls)["cmd"]
    _opts, _image, container_cmd = _split_docker_run_args(run_cmd)
    assert len(container_cmd) >= 3 and container_cmd[:2] == ["python", "-c"], (
        f"Expected Python staging bootstrap command, got {container_cmd!r}"
    )
    return container_cmd[2]


def _run_staging_bootstrap(
    bootstrap_src: str,
    *,
    input_dir: Path,
    workspace_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Tuple[Optional[int], str, List[Tuple[str, List[str]]]]:
    """
    Execute the container staging bootstrap in-process against isolated tmp_path
    directories with os.execvp mocked so no user code is executed.
    """
    import pathlib

    real_path = pathlib.Path

    class _MappedPath:
        def __new__(cls, raw: Any, *parts: Any) -> Path:
            joined = str(raw)
            if not parts and joined == "/input":
                return real_path(input_dir)
            if not parts and joined == "/workspace":
                return real_path(workspace_dir)
            return real_path(raw, *parts)

    exec_calls: List[Tuple[str, List[str]]] = []
    stderr_capture = io.StringIO()
    exit_code: Optional[int] = None

    monkeypatch.setattr(pathlib, "Path", _MappedPath)
    monkeypatch.setattr(sys, "argv", ["python", "python", "/workspace/main.py"])
    monkeypatch.setattr(sys, "stderr", stderr_capture)
    monkeypatch.setattr(
        os,
        "execvp",
        lambda file_arg, argv: exec_calls.append((file_arg, list(argv))),
    )

    ns: Dict[str, Any] = {"__name__": "__main__"}
    try:
        exec(compile(bootstrap_src, "<sandbox_bootstrap>", "exec"), ns)
    except SystemExit as exc:
        exit_code = exc.code if isinstance(exc.code, int) else 1
    return exit_code, stderr_capture.getvalue(), exec_calls


class TestHardeningEdgeCases:
    def test_timeout_kills_and_reaps_docker_process_with_wait(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls, fake_run, fake_popen = _make_docker_spy(
            raise_on_run=subprocess.TimeoutExpired(cmd="docker run", timeout=3)
        )
        _patch_docker(monkeypatch, fake_run, fake_popen)

        result = run_in_sandbox(code="while True: pass", timeout=3)

        assert result["status"] == "timeout"
        assert result["returncode"] == -1
        run_entry = _find_docker_run_call(calls)
        proc = run_entry.get("popen")
        assert proc is not None, "Expected Popen-based Docker execution"
        assert proc.killed is True, "Timed-out Docker CLI process must be killed"
        assert proc.reaped_after_kill is True, (
            "Timed-out Docker CLI process must be reaped via wait() after kill()"
        )
        assert len(proc.wait_calls) >= 2

        container_names = _extract_flag_values(run_entry["cmd"], "--name")
        rm_calls = [
            c["cmd"]
            for c in calls
            if len(c["cmd"]) >= 3
            and Path(c["cmd"][0]).name.lower() in {"docker", "docker.exe"}
            and c["cmd"][1] == "rm"
        ]
        assert rm_calls and any(
            container_names[0] in rc and ("-f" in rc or "--force" in rc) for rc in rm_calls
        )

    def test_output_overflow_kills_and_reaps_docker_process_with_wait(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        max_bytes = TestBoundedOutputControls._max_output_bytes()
        calls, fake_run, fake_popen = _make_docker_spy(
            run_stdout="A" * (max_bytes + 8192),
            run_stderr="",
        )
        _patch_docker(monkeypatch, fake_run, fake_popen)

        result = run_in_sandbox(code="print('A' * 100000)")

        assert result["status"] == "error"
        assert result["returncode"] == -1
        run_entry = _find_docker_run_call(calls)
        proc = run_entry.get("popen")
        assert proc is not None, "Expected Popen-based Docker execution"
        assert proc.killed is True, "Overflowed Docker CLI process must be killed"
        assert proc.reaped_after_kill is True, (
            "Overflowed Docker CLI process must be reaped via wait() after kill()"
        )

        container_names = _extract_flag_values(run_entry["cmd"], "--name")
        rm_calls = [
            c["cmd"]
            for c in calls
            if len(c["cmd"]) >= 3
            and Path(c["cmd"][0]).name.lower() in {"docker", "docker.exe"}
            and c["cmd"][1] == "rm"
        ]
        assert rm_calls and any(
            container_names[0] in rc and ("-f" in rc or "--force" in rc) for rc in rm_calls
        )

    def test_staging_skips_or_rejects_special_files_without_hanging(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        calls, fake_run, fake_popen = _make_docker_spy()
        _patch_docker(monkeypatch, fake_run, fake_popen)
        run_in_sandbox(code="print('ok')")
        bootstrap_src = _extract_bootstrap_script(calls)

        input_dir = tmp_path / "input"
        workspace_dir = tmp_path / "workspace"
        input_dir.mkdir()
        workspace_dir.mkdir()

        (input_dir / "main.py").write_text("print('safe')\n", encoding="utf-8")
        special_modes = {
            "bad.fifo": stat.S_IFIFO | 0o600,
            "app.sock": stat.S_IFSOCK | 0o777,
            "dev.chr": stat.S_IFCHR | 0o666,
        }
        for name in special_modes:
            (input_dir / name).write_bytes(b"")

        real_stat = os.stat
        real_lstat = os.lstat
        real_copyfile = shutil.copyfile
        real_open = builtins.open

        def fake_stat(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
            res = real_stat(path, *args, **kwargs)
            name = Path(path).name
            if name in special_modes:
                vals = list(res)
                vals[0] = special_modes[name]
                return os.stat_result(vals)
            return res

        def fake_lstat(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
            res = real_lstat(path, *args, **kwargs)
            name = Path(path).name
            if name in special_modes:
                vals = list(res)
                vals[0] = special_modes[name]
                return os.stat_result(vals)
            return res

        def guarded_copyfile(src: Any, dst: Any, *args: Any, **kwargs: Any) -> Any:
            if Path(src).name in special_modes:
                raise AssertionError(f"Staging must never copy special non-regular file: {src}")
            return real_copyfile(src, dst, *args, **kwargs)

        def guarded_open(file: Any, *args: Any, **kwargs: Any) -> Any:
            if isinstance(file, (str, os.PathLike)) and Path(file).name in special_modes:
                raise AssertionError(f"Staging must never open special non-regular file: {file}")
            return real_open(file, *args, **kwargs)

        monkeypatch.setattr(os, "stat", fake_stat)
        monkeypatch.setattr(os, "lstat", fake_lstat)
        monkeypatch.setattr(shutil, "copyfile", guarded_copyfile)
        monkeypatch.setattr(builtins, "open", guarded_open)

        exit_code, _err, exec_calls = _run_staging_bootstrap(
            bootstrap_src,
            input_dir=input_dir,
            workspace_dir=workspace_dir,
            monkeypatch=monkeypatch,
        )

        for name in special_modes:
            assert not (workspace_dir / name).exists(), f"Special file {name} must not be staged"

        if exit_code is None:
            assert exec_calls, "Expected execution when special files are safely skipped"
            assert (workspace_dir / "main.py").read_text(encoding="utf-8") == "print('safe')\n"
        else:
            assert exit_code != 0
            assert not exec_calls

    def test_staging_reports_directory_scan_errors_without_incomplete_exec(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        calls, fake_run, fake_popen = _make_docker_spy()
        _patch_docker(monkeypatch, fake_run, fake_popen)
        run_in_sandbox(code="print('ok')")
        bootstrap_src = _extract_bootstrap_script(calls)

        input_dir = tmp_path / "input"
        workspace_dir = tmp_path / "workspace"
        restricted_dir = input_dir / "restricted_dir"
        restricted_dir.mkdir(parents=True)
        workspace_dir.mkdir()
        (input_dir / "main.py").write_text("print('ok')\n", encoding="utf-8")
        (restricted_dir / "secret.py").write_text("x = 1\n", encoding="utf-8")

        real_scandir = os.scandir

        def failing_scandir(path: Any = ".") -> Any:
            if Path(path).resolve() == restricted_dir.resolve():
                raise PermissionError(13, "Permission denied", str(path))
            return real_scandir(path)

        monkeypatch.setattr(os, "scandir", failing_scandir)

        exit_code, stderr_text, exec_calls = _run_staging_bootstrap(
            bootstrap_src,
            input_dir=input_dir,
            workspace_dir=workspace_dir,
            monkeypatch=monkeypatch,
        )

        assert exit_code is not None and exit_code != 0, (
            "Directory scan error must abort staging with non-zero exit code"
        )
        assert not exec_calls, (
            "Staging must NEVER execute user code with a silently incomplete workspace"
        )
        assert "permission denied" in stderr_text.lower() or "staging failed" in stderr_text.lower()

    def test_overflow_runs_container_cleanup_before_blocked_reader_thread_timeout(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        max_bytes = TestBoundedOutputControls._max_output_bytes()
        rm_called = threading.Event()
        stderr_unblocked_by_rm = {"ok": False}

        def wait_for_rm() -> None:
            if rm_called.wait(timeout=2.0):
                stderr_unblocked_by_rm["ok"] = True

        def mark_rm(_cmd: List[str]) -> None:
            rm_called.set()

        calls, fake_run, fake_popen = _make_docker_spy(
            run_stdout="A" * (max_bytes + 8192),
            run_stderr="err\n",
            on_rm=mark_rm,
            on_stderr_read=wait_for_rm,
        )
        _patch_docker(monkeypatch, fake_run, fake_popen)

        start = time.monotonic()
        result = run_in_sandbox(code="print('A' * 100000)", timeout=15)
        elapsed = time.monotonic() - start

        assert result["status"] == "error"
        assert result["returncode"] == -1
        assert rm_called.is_set()
        assert stderr_unblocked_by_rm["ok"], (
            "Container cleanup (docker rm -f) must run promptly on overflow without waiting for full timeout"
        )
        assert elapsed < 3.0
        assert _find_docker_run_call(calls)

    @pytest.mark.parametrize(
        "raced_mode",
        [stat.S_IFLNK | 0o777, stat.S_IFIFO | 0o600],
    )
    def test_staging_aborts_on_symlink_or_fifo_replacement_race(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, raced_mode: int
    ) -> None:
        calls, fake_run, fake_popen = _make_docker_spy()
        _patch_docker(monkeypatch, fake_run, fake_popen)
        run_in_sandbox(code="print('ok')")
        bootstrap_src = _extract_bootstrap_script(calls)

        input_dir = tmp_path / "input"
        workspace_dir = tmp_path / "workspace"
        input_dir.mkdir()
        workspace_dir.mkdir()
        target_file = input_dir / "main.py"
        target_file.write_text("print('ok')\n", encoding="utf-8")

        real_open = os.open
        real_fstat = os.fstat
        raced_fds: set[int] = set()

        def tracking_open(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
            fd = real_open(path, flags, *args, **kwargs)
            if Path(path).name == "main.py":
                raced_fds.add(fd)
            return fd

        def raced_fstat(fd: int) -> os.stat_result:
            res = real_fstat(fd)
            if fd in raced_fds:
                vals = list(res)
                vals[0] = raced_mode
                return os.stat_result(vals)
            return res

        monkeypatch.setattr(os, "open", tracking_open)
        monkeypatch.setattr(os, "fstat", raced_fstat)

        exit_code, stderr_text, exec_calls = _run_staging_bootstrap(
            bootstrap_src,
            input_dir=input_dir,
            workspace_dir=workspace_dir,
            monkeypatch=monkeypatch,
        )

        assert exit_code is not None and exit_code != 0
        assert not exec_calls, "Symlink/FIFO TOCTOU race must abort before executing user code"
        assert not (workspace_dir / "main.py").exists()
        assert "non-regular" in stderr_text.lower() or "staging failed" in stderr_text.lower()

    def test_staging_blocks_symlink_traversal_outside_input(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        calls, fake_run, fake_popen = _make_docker_spy()
        _patch_docker(monkeypatch, fake_run, fake_popen)
        run_in_sandbox(code="print('ok')")
        bootstrap_src = _extract_bootstrap_script(calls)

        input_dir = tmp_path / "input"
        workspace_dir = tmp_path / "workspace"
        outside_file = tmp_path / "host_secret.txt"
        input_dir.mkdir()
        workspace_dir.mkdir()
        outside_file.write_text("SECRET_TOKEN\n", encoding="utf-8")
        (input_dir / "escape.txt").write_text("placeholder\n", encoding="utf-8")

        real_resolve = Path.resolve

        def fake_resolve(self: Path, *args: Any, **kwargs: Any) -> Path:
            if self.name == "escape.txt":
                return real_resolve(outside_file)
            return real_resolve(self, *args, **kwargs)

        monkeypatch.setattr(Path, "resolve", fake_resolve)

        exit_code, stderr_text, exec_calls = _run_staging_bootstrap(
            bootstrap_src,
            input_dir=input_dir,
            workspace_dir=workspace_dir,
            monkeypatch=monkeypatch,
        )

        assert exit_code is not None and exit_code != 0
        assert not exec_calls
        assert not (workspace_dir / "escape.txt").exists()
        assert "traversal" in stderr_text.lower() or "outside" in stderr_text.lower()

    def test_staging_aborts_on_disk_full_enospc(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        calls, fake_run, fake_popen = _make_docker_spy()
        _patch_docker(monkeypatch, fake_run, fake_popen)
        run_in_sandbox(code="print('ok')")
        bootstrap_src = _extract_bootstrap_script(calls)

        input_dir = tmp_path / "input"
        workspace_dir = tmp_path / "workspace"
        input_dir.mkdir()
        workspace_dir.mkdir()
        (input_dir / "main.py").write_text("print('big')\n", encoding="utf-8")

        def fail_enospc(*_args: Any, **_kwargs: Any) -> None:
            raise OSError(errno.ENOSPC, "No space left on device")

        monkeypatch.setattr(shutil, "copyfileobj", fail_enospc)

        exit_code, stderr_text, exec_calls = _run_staging_bootstrap(
            bootstrap_src,
            input_dir=input_dir,
            workspace_dir=workspace_dir,
            monkeypatch=monkeypatch,
        )

        assert exit_code is not None and exit_code != 0
        assert not exec_calls
        assert "no space left" in stderr_text.lower() or "staging failed" in stderr_text.lower()

    @pytest.mark.parametrize(
        "unc_path",
        [
            r"\\evil-server\share\payload.py",
            "//evil-server/share/payload.py",
        ],
    )
    def test_rejects_unc_paths_in_command_and_working_dir(
        self, monkeypatch: pytest.MonkeyPatch, unc_path: str
    ) -> None:
        calls, fake_run, fake_popen = _make_docker_spy()
        _patch_docker(monkeypatch, fake_run, fake_popen)

        cmd_res = run_in_sandbox(command=["python", unc_path])
        assert cmd_res["status"] == "error"
        assert cmd_res["output"] is None
        assert cmd_res["returncode"] == -1
        assert "unc" in str(cmd_res["errors"]).lower()

        wd_res = run_in_sandbox(command=["python", "-m", "pytest"], working_dir=unc_path)
        assert wd_res["status"] == "error"
        assert wd_res["output"] is None
        assert wd_res["returncode"] == -1
        assert "unc" in str(wd_res["errors"]).lower()

        assert not _find_docker_run_calls(calls)

    @pytest.mark.parametrize("bad_timeout", [True, False, "10", 1.5])
    def test_rejects_boolean_and_non_integer_timeouts(self, bad_timeout: Any) -> None:
        result = run_in_sandbox(code="print(1)", timeout=bad_timeout)
        assert result["status"] == "error"
        assert result["output"] is None
        assert result["returncode"] == -1
        assert "timeout" in str(result["errors"]).lower()

    def test_rejects_regular_file_as_working_dir(self, tmp_path: Path) -> None:
        not_a_dir = tmp_path / "file.py"
        not_a_dir.write_text("x = 1\n", encoding="utf-8")

        result = run_in_sandbox(command=["python", "file.py"], working_dir=str(not_a_dir))
        assert result["status"] == "error"
        assert result["output"] is None
        assert result["returncode"] == -1
        assert result["errors"]

    def test_posix_non_root_host_uses_private_permissions_and_matching_uid_gid(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls, fake_run, fake_popen = _make_docker_spy()
        _patch_docker(monkeypatch, fake_run, fake_popen)

        chmod_calls: List[Tuple[Path, int]] = []
        real_chmod = os.chmod

        def spy_chmod(path: Union[str, os.PathLike[str]], mode: int) -> None:
            chmod_calls.append((Path(path), mode))
            real_chmod(path, mode)

        class _OsProxy:
            def __getattr__(self, item: str) -> Any:
                overrides = {
                    "name": "posix",
                    "getuid": lambda: 1000,
                    "getgid": lambda: 1000,
                    "chmod": spy_chmod,
                }
                if item in overrides:
                    return overrides[item]
                return getattr(os, item)

        monkeypatch.setattr(sandbox_mod, "os", _OsProxy())

        res = run_in_sandbox(code="print('ok')")
        assert res["status"] == "success"

        cmd = _find_docker_run_call(calls)["cmd"]
        assert _extract_flag_values(cmd, "--user") == ["1000:1000"]

        tmpfs_map = dict(_parse_tmpfs_spec(spec) for spec in _extract_flag_values(cmd, "--tmpfs"))
        for target in ("/workspace", "/tmp"):
            opts = tmpfs_map[target]
            assert opts.get("uid") == "1000"
            assert opts.get("gid") == "1000"
            assert opts.get("mode") == "0700"

        assert len(chmod_calls) == 2
        modes_by_name = {p.name: mode for p, mode in chmod_calls}
        assert modes_by_name["main.py"] == 0o600
        dir_modes = [mode for p, mode in chmod_calls if p.name != "main.py"]
        assert dir_modes == [0o700]
        assert all((mode & 0o077) == 0 for _p, mode in chmod_calls)

    def test_posix_root_host_drops_to_nobody_and_chowns_private_temp_files(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls, fake_run, fake_popen = _make_docker_spy()
        _patch_docker(monkeypatch, fake_run, fake_popen)

        chmod_calls: List[Tuple[Path, int]] = []
        chown_calls: List[Tuple[Path, int, int]] = []
        real_chmod = os.chmod

        def spy_chmod(path: Union[str, os.PathLike[str]], mode: int) -> None:
            chmod_calls.append((Path(path), mode))
            real_chmod(path, mode)

        def spy_chown(path: Union[str, os.PathLike[str]], uid: int, gid: int) -> None:
            chown_calls.append((Path(path), uid, gid))

        class _OsProxy:
            def __getattr__(self, item: str) -> Any:
                overrides = {
                    "name": "posix",
                    "getuid": lambda: 0,
                    "getgid": lambda: 0,
                    "chmod": spy_chmod,
                    "chown": spy_chown,
                }
                if item in overrides:
                    return overrides[item]
                return getattr(os, item)

        monkeypatch.setattr(sandbox_mod, "os", _OsProxy())

        res = run_in_sandbox(code="print('ok')")
        assert res["status"] == "success"

        cmd = _find_docker_run_call(calls)["cmd"]
        assert _extract_flag_values(cmd, "--user") == ["65534:65534"]

        tmpfs_map = dict(_parse_tmpfs_spec(spec) for spec in _extract_flag_values(cmd, "--tmpfs"))
        for target in ("/workspace", "/tmp"):
            opts = tmpfs_map[target]
            assert opts.get("uid") == "65534"
            assert opts.get("gid") == "65534"
            assert opts.get("mode") == "0700"

        assert all((mode & 0o077) == 0 for _p, mode in chmod_calls)
        assert len(chown_calls) == 2
        assert all(uid == 65534 and gid == 65534 for _p, uid, gid in chown_calls)

    def test_windows_host_uses_nobody_without_world_readable_chmod(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls, fake_run, fake_popen = _make_docker_spy()
        _patch_docker(monkeypatch, fake_run, fake_popen)

        chmod_calls: List[Tuple[Path, int]] = []

        def forbid_chmod(path: Union[str, os.PathLike[str]], mode: int) -> None:
            chmod_calls.append((Path(path), mode))

        class _OsProxy:
            def __getattr__(self, item: str) -> Any:
                if item == "name":
                    return "nt"
                if item == "chmod":
                    return forbid_chmod
                return getattr(os, item)

        monkeypatch.setattr(sandbox_mod, "os", _OsProxy())

        res = run_in_sandbox(code="print('ok')")
        assert res["status"] == "success"
        assert chmod_calls == []

        cmd = _find_docker_run_call(calls)["cmd"]
        assert _extract_flag_values(cmd, "--user") == ["65534:65534"]

        tmpfs_map = dict(_parse_tmpfs_spec(spec) for spec in _extract_flag_values(cmd, "--tmpfs"))
        for target in ("/workspace", "/tmp"):
            opts = tmpfs_map[target]
            assert opts.get("uid") == "65534"
            assert opts.get("gid") == "65534"
            assert opts.get("mode") == "0700"

    def test_caller_working_dir_permissions_not_modified(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        calls, fake_run, fake_popen = _make_docker_spy()
        _patch_docker(monkeypatch, fake_run, fake_popen)

        workspace = tmp_path / "caller_ws"
        workspace.mkdir()
        (workspace / "script.py").write_text("print('ok')\n", encoding="utf-8")

        perm_mutations: List[Tuple[str, Path]] = []

        class _OsProxy:
            def __getattr__(self, item: str) -> Any:
                if item == "name":
                    return "posix"
                if item == "getuid":
                    return lambda: 1000
                if item == "getgid":
                    return lambda: 1000
                if item == "chmod":
                    return lambda p, _m: perm_mutations.append(("chmod", Path(p)))
                if item == "chown":
                    return lambda p, _u, _g: perm_mutations.append(("chown", Path(p)))
                return getattr(os, item)

        monkeypatch.setattr(sandbox_mod, "os", _OsProxy())

        res = run_in_sandbox(
            command=["python", "script.py"],
            working_dir=str(workspace),
        )
        assert res["status"] == "success"
        assert perm_mutations == []


def _is_live_docker_sandbox_ready() -> bool:
    docker_bin = shutil.which("docker")
    if not docker_bin:
        return False
    try:
        info_res = subprocess.run(
            [docker_bin, "info"],
            capture_output=True,
            text=True,
            timeout=3,
            shell=False,
        )
        if info_res.returncode != 0:
            return False
        img_res = subprocess.run(
            [docker_bin, "image", "inspect", sandbox_mod.DEFAULT_SANDBOX_IMAGE],
            capture_output=True,
            text=True,
            timeout=3,
            shell=False,
        )
        return img_res.returncode == 0
    except Exception:
        return False


@pytest.mark.docker
@pytest.mark.skipif(
    not _is_live_docker_sandbox_ready(),
    reason="Live Docker daemon or securecode-sandbox:latest image unavailable",
)
class TestDockerIntegration:
    def test_live_non_root_execution(self) -> None:
        expected_uid, expected_gid = sandbox_mod._resolve_container_uid_gid()
        assert expected_uid > 0 and expected_gid > 0
        res = run_in_sandbox(code="import os; print(f'{os.getuid()}:{os.getgid()}')", timeout=10)
        assert res["status"] == "success"
        assert res["output"] == f"{expected_uid}:{expected_gid}"

    def test_live_network_isolation(self) -> None:
        code = (
            "import socket\n"
            "try:\n"
            "    socket.create_connection(('1.1.1.1', 53), timeout=1)\n"
            "    print('NETWORK_REACHABLE')\n"
            "except OSError as exc:\n"
            "    print('BLOCKED', type(exc).__name__)\n"
        )
        res = run_in_sandbox(code=code, timeout=10)
        assert res["status"] == "success"
        assert str(res["output"]).startswith("BLOCKED ")

    def test_live_read_only_root_and_input(self) -> None:
        code = (
            "for p in ('/etc/sec_test', '/input/sec_test'):\n"
            "    try:\n"
            "        open(p, 'w').write('x')\n"
            "        print('WRITABLE', p)\n"
            "    except OSError:\n"
            "        print('RO', p)\n"
        )
        res = run_in_sandbox(code=code, timeout=10)
        assert res["status"] == "success"
        assert "RO /etc/sec_test" in str(res["output"])
        assert "RO /input/sec_test" in str(res["output"])
        assert "WRITABLE" not in str(res["output"])

    def test_live_bounded_tmpfs_workspace_quota(self) -> None:
        code = (
            "try:\n"
            "    with open('/workspace/big.bin', 'wb') as f:\n"
            "        f.write(b'x' * (36 * 1024 * 1024))\n"
            "    print('UNBOUNDED')\n"
            "except OSError as exc:\n"
            "    print('BOUNDED', exc.errno)\n"
        )
        res = run_in_sandbox(code=code, timeout=10)
        assert res["status"] == "success"
        assert "BOUNDED" in str(res["output"])

    def test_live_noexec_blocks_script_execution(self) -> None:
        code = (
            "import os, subprocess\n"
            "p = '/workspace/run.sh'\n"
            "open(p, 'w').write('#!/bin/sh\\necho EXEC\\n')\n"
            "os.chmod(p, 0o755)\n"
            "try:\n"
            "    subprocess.run([p], check=True)\n"
            "    print('EXECUTED')\n"
            "except PermissionError:\n"
            "    print('NOEXEC_BLOCKED')\n"
        )
        res = run_in_sandbox(code=code, timeout=10)
        assert res["status"] == "success"
        assert res["output"] == "NOEXEC_BLOCKED"

    def test_live_timeout_and_cleanup(self) -> None:
        res = run_in_sandbox(code="import time; time.sleep(30)", timeout=2)
        assert res["status"] == "timeout"
        assert res["returncode"] == -1
        ps = subprocess.run(
            ["docker", "ps", "-q", "--filter", "name=securecode-sbx-"],
            capture_output=True,
            text=True,
            timeout=5,
            shell=False,
        )
        assert ps.stdout.strip() == ""

    def test_live_output_overflow_termination(self) -> None:
        res = run_in_sandbox(code="print('A' * 200000)", timeout=10)
        assert res["status"] == "error"
        assert res["returncode"] == -1
        assert "truncat" in str(res["errors"]).lower()
        assert len(str(res["output"] or "").encode("utf-8")) <= sandbox_mod.DEFAULT_MAX_OUTPUT_BYTES

    def test_live_pytest_inside_sandbox(self, tmp_path: Path) -> None:
        (tmp_path / "target.py").write_text("def add(a, b): return a + b\n", encoding="utf-8")
        (tmp_path / "test_target.py").write_text(
            "import target\ndef test_add(): assert target.add(2, 3) == 5\n",
            encoding="utf-8",
        )
        res = run_in_sandbox(
            command=[sys.executable, "-m", "pytest", "-q"],
            timeout=15,
            working_dir=str(tmp_path),
        )
        assert res["status"] == "success"
        assert "1 passed" in str(res["output"])
