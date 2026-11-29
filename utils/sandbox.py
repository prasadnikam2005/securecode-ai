from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Dict, List, Optional, Tuple


DEFAULT_SANDBOX_IMAGE = "securecode-sandbox:latest"
DEFAULT_CONTAINER_UID = 65534
DEFAULT_CONTAINER_GID = 65534
DEFAULT_CONTAINER_USER = f"{DEFAULT_CONTAINER_UID}:{DEFAULT_CONTAINER_GID}"
DEFAULT_MEMORY_LIMIT = "256m"
DEFAULT_MEMORY_SWAP = "256m"
DEFAULT_CPU_LIMIT = "1.0"
DEFAULT_PIDS_LIMIT = 64
DEFAULT_WORKSPACE_TMPFS_SIZE = "32m"
DEFAULT_TMPFS_SIZE = "64m"
DEFAULT_WORKSPACE_TMPFS_SPEC = (
    f"/workspace:rw,noexec,nosuid,nodev,size={DEFAULT_WORKSPACE_TMPFS_SIZE},"
    f"uid={DEFAULT_CONTAINER_UID},gid={DEFAULT_CONTAINER_GID},mode=0700"
)
DEFAULT_TMPFS_SPEC = (
    f"/tmp:rw,noexec,nosuid,nodev,size={DEFAULT_TMPFS_SIZE},"
    f"uid={DEFAULT_CONTAINER_UID},gid={DEFAULT_CONTAINER_GID},mode=0700"
)
DEFAULT_MAX_OUTPUT_BYTES = 65536
OUTPUT_READ_CHUNK_BYTES = 4096

DOCKER_PREFLIGHT_TIMEOUT = 5
DOCKER_CLEANUP_TIMEOUT = 5
DOCKER_INFRA_EXIT_CODES = {125, 126, 127}

# Strict allowlist for Docker CLI subprocesses; excludes GROQ_API_KEY, tokens,
# Python injection vars (PYTHONPATH/PYTHONSTARTUP), and arbitrary host secrets.
_ALLOWED_DOCKER_CLI_ENV_VARS = (
    "PATH",
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "TEMP",
    "TMP",
    "USERPROFILE",
    "HOMEDRIVE",
    "HOMEPATH",
    "LOCALAPPDATA",
    "APPDATA",
    "HOME",
    "DOCKER_HOST",
    "DOCKER_CONTEXT",
    "DOCKER_CONFIG",
    "DOCKER_TLS_VERIFY",
    "DOCKER_CERT_PATH",
)

_CONTAINER_SAFE_ENV = (
    "PYTHONDONTWRITEBYTECODE=1",
    "PYTHONUNBUFFERED=1",
    "HOME=/tmp",
    "TMPDIR=/tmp",
)

_PYTHON_EXECUTABLES = {"python", "python.exe", "python3", "python3.exe"}

_DOCKER_DIAGNOSTIC_MARKERS = (
    "docker:",
    "error response from daemon",
    "oci runtime",
    "executable file not found",
    "unknown flag",
    "invalid reference format",
    "cannot start container",
    "failed to create task",
)

# Static container-side bootstrap: copies /input (mounted :ro) into bounded
# tmpfs /workspace, accepting only regular files/directories inside /input,
# using descriptor-based O_NOFOLLOW + fstat() verification to prevent symlink
# replacement races, and aborting immediately if directory scanning fails.
_STAGE_AND_EXEC_BOOTSTRAP = (
    "import os, shutil, stat, sys\n"
    "from pathlib import Path\n"
    "src_root = Path('/input').resolve()\n"
    "dst_root = Path('/workspace')\n"
    "open_flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_BINARY', 0)\n"
    "def _on_walk_error(exc):\n"
    "    raise exc\n"
    "try:\n"
    "    for root, dirs, files in os.walk(src_root, followlinks=False, onerror=_on_walk_error):\n"
    "        cur = Path(root)\n"
    "        rel_dir = cur.relative_to(src_root)\n"
    "        safe_dirs = []\n"
    "        for d in dirs:\n"
    "            dp = cur / d\n"
    "            d_mode = os.lstat(dp).st_mode\n"
    "            if stat.S_ISLNK(d_mode) or not stat.S_ISDIR(d_mode):\n"
    "                continue\n"
    "            dp.resolve().relative_to(src_root)\n"
    "            (dst_root / rel_dir / d).mkdir(parents=True, exist_ok=True)\n"
    "            safe_dirs.append(d)\n"
    "        dirs[:] = safe_dirs\n"
    "        for f in files:\n"
    "            fp = cur / f\n"
    "            f_mode = os.lstat(fp).st_mode\n"
    "            if stat.S_ISLNK(f_mode) or not stat.S_ISREG(f_mode):\n"
    "                continue\n"
    "            fp.resolve().relative_to(src_root)\n"
    "            target = dst_root / rel_dir / f\n"
    "            target.parent.mkdir(parents=True, exist_ok=True)\n"
    "            fd = os.open(fp, open_flags)\n"
    "            try:\n"
    "                st = os.fstat(fd)\n"
    "                if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):\n"
    "                    raise OSError(f'Refusing non-regular file during staging: {fp}')\n"
    "                with os.fdopen(fd, 'rb') as src_fh:\n"
    "                    fd = -1\n"
    "                    with open(target, 'wb') as dst_fh:\n"
    "                        shutil.copyfileobj(src_fh, dst_fh)\n"
    "            finally:\n"
    "                if fd >= 0:\n"
    "                    os.close(fd)\n"
    "except OSError as exc:\n"
    "    sys.stderr.write(f'Sandbox workspace staging failed: {exc}\\n')\n"
    "    sys.exit(1)\n"
    "except ValueError as exc:\n"
    "    sys.stderr.write(f'Sandbox symlink traversal blocked: {exc}\\n')\n"
    "    sys.exit(1)\n"
    "os.execvp(sys.argv[1], sys.argv[1:])\n"
)


def _error_result(message: str, returncode: int = -1) -> Dict[str, object]:
    return {
        "status": "error",
        "output": None,
        "errors": message,
        "returncode": returncode,
    }


def _sanitized_host_env() -> Dict[str, str]:
    """
    Build a minimal allowlisted environment for Docker CLI subprocesses so host
    credentials and arbitrary environment variables are never inherited.
    """
    return {
        key: os.environ[key]
        for key in _ALLOWED_DOCKER_CLI_ENV_VARS
        if key in os.environ and os.environ[key] != ""
    }


def _get_sandbox_image() -> str:
    image = os.environ.get("SECURECODE_SANDBOX_IMAGE", DEFAULT_SANDBOX_IMAGE).strip()
    if not image:
        image = DEFAULT_SANDBOX_IMAGE
    if image.startswith("-") or any(ch.isspace() for ch in image):
        raise ValueError("Invalid sandbox image configuration.")
    return image


def _parse_memory_bytes(spec: str) -> int:
    match = re.fullmatch(r"\s*(\d+)\s*([kmgt]?i?b?)?\s*", spec.lower())
    if not match:
        raise ValueError(f"Invalid memory limit specification: {spec!r}")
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
        raise ValueError(f"Unsupported memory unit in {spec!r}")
    return amount * multipliers[unit]


def _validate_resource_limits(
    memory_limit: str,
    memory_swap: str,
    cpu_limit: str,
    pids_limit: int,
) -> None:
    mem_bytes = _parse_memory_bytes(memory_limit)
    swap_bytes = _parse_memory_bytes(memory_swap)
    if mem_bytes <= 0:
        raise ValueError("Container memory limit must be strictly positive.")
    if swap_bytes <= 0 or swap_bytes > mem_bytes:
        raise ValueError("Container memory-swap limit must be positive and <= memory limit.")

    cpu_val = float(cpu_limit)
    if not math.isfinite(cpu_val) or cpu_val <= 0:
        raise ValueError("Container CPU limit must be finite and strictly positive.")

    if isinstance(pids_limit, bool) or not isinstance(pids_limit, int) or pids_limit <= 0:
        raise ValueError("Container PID limit must be a positive integer.")


def _verify_docker_ready(
    image: str,
    docker_env: Dict[str, str],
) -> Tuple[Optional[str], Optional[str]]:
    """
    Verify Docker CLI, running daemon, and local sandbox image exist.
    Fails closed without ever pulling images or falling back to host execution.
    """
    docker_bin = shutil.which("docker")
    if not docker_bin:
        return None, "Docker CLI is not available; refusing host subprocess execution."

    try:
        info_res = subprocess.run(
            [docker_bin, "info"],
            capture_output=True,
            text=True,
            timeout=DOCKER_PREFLIGHT_TIMEOUT,
            env=docker_env,
            shell=False,
        )
    except subprocess.TimeoutExpired:
        return None, "Docker daemon readiness check timed out; execution rejected."
    except OSError as exc:
        return None, f"Docker daemon check failed: {exc}"

    if info_res.returncode != 0:
        detail = (info_res.stderr or info_res.stdout or "Docker daemon unavailable.").strip()
        return None, f"Docker daemon is not available: {detail}"

    try:
        inspect_res = subprocess.run(
            [docker_bin, "image", "inspect", image],
            capture_output=True,
            text=True,
            timeout=DOCKER_PREFLIGHT_TIMEOUT,
            env=docker_env,
            shell=False,
        )
    except subprocess.TimeoutExpired:
        return None, f"Docker image check for '{image}' timed out; execution rejected."
    except OSError as exc:
        return None, f"Docker image check failed: {exc}"

    if inspect_res.returncode != 0:
        detail = (inspect_res.stderr or inspect_res.stdout or "Image not found locally.").strip()
        return None, f"Sandbox image '{image}' is unavailable locally: {detail}"

    return docker_bin, None


def _is_host_python_executable(token: str) -> bool:
    if not token:
        return False
    if token == sys.executable:
        return True
    name = Path(token).name.lower()
    return name in _PYTHON_EXECUTABLES


def _translate_container_command(
    command: Optional[List[str]],
    exec_dir: Path,
    has_main_file: bool,
) -> Tuple[Optional[List[str]], Optional[str]]:
    """
    Translate a caller command into a container-safe command rooted at /workspace.
    Host Python executables are mapped to container `python` and host paths inside
    `exec_dir` are mapped to `/workspace/...`; other host paths are rejected.
    """
    if not command:
        if not has_main_file:
            return None, "No executable file was created for default execution."
        return ["python", "/workspace/main.py"], None

    translated: List[str] = []
    resolved_exec_dir = exec_dir.resolve()

    for idx, raw_token in enumerate(command):
        token = str(raw_token)
        if idx == 0 and _is_host_python_executable(token):
            translated.append("python")
            continue

        # Reject Windows/POSIX UNC network paths explicitly.
        if token.startswith(("\\\\", "//")):
            return None, f"UNC/network path is not allowed: {token}"

        # Rewrite paths inside the mounted input directory to /workspace; reject host paths outside.
        is_windows_drive = bool(re.match(r"^[A-Za-z]:", token))
        is_posix_abs = token.startswith("/")
        if is_windows_drive or (is_posix_abs and not token.startswith("/workspace")):
            try:
                rel = Path(token).resolve().relative_to(resolved_exec_dir)
                rel_posix = rel.as_posix()
                translated.append(
                    "/workspace" if rel_posix == "." else f"/workspace/{rel_posix}"
                )
            except ValueError:
                return None, f"Host path outside isolated workspace is not allowed: {token}"
            continue

        translated.append(token)

    return translated, None


def _resolve_container_uid_gid() -> Tuple[int, int]:
    """
    Resolve an unprivileged container UID/GID compatible with `/input:ro`.

    - Windows Docker Desktop (os.name == "nt") maps NTFS permissions across the
      VM boundary so 65534:65534 can read the mount while host NTFS ACLs keep the
      temporary directory private to the current user.
    - Non-root POSIX hosts (uid > 0) run the container as the host user's own
      unprivileged UID/GID so 0700/0600 temp files stay private on the host and
      readable inside the container without world-readable chmods.
    - Root POSIX hosts (uid == 0) always drop to 65534:65534.
    """
    if os.name != "nt" and hasattr(os, "getuid") and hasattr(os, "getgid"):
        host_uid = os.getuid()
        host_gid = os.getgid()
        if host_uid > 0:
            safe_gid = host_gid if host_gid > 0 else DEFAULT_CONTAINER_GID
            return host_uid, safe_gid
    return DEFAULT_CONTAINER_UID, DEFAULT_CONTAINER_GID


def _build_tmpfs_spec(target: str, size: str, uid: int, gid: int) -> str:
    return f"{target}:rw,noexec,nosuid,nodev,size={size},uid={uid},gid={gid},mode=0700"


def _secure_auto_temp_permissions(
    exec_dir: Path,
    main_file: Optional[Path],
    container_uid: int,
    container_gid: int,
) -> None:
    """
    Keep auto-created host temporary files private (0700 dir, 0600 file on POSIX;
    default private NTFS ACLs on Windows) while readable by container_uid.
    """
    if os.name == "nt":
        return

    os.chmod(exec_dir, 0o700)
    if main_file is not None:
        os.chmod(main_file, 0o600)

    if hasattr(os, "getuid") and os.getuid() == 0 and hasattr(os, "chown"):
        os.chown(exec_dir, container_uid, container_gid)
        if main_file is not None:
            os.chown(main_file, container_uid, container_gid)


def _build_docker_run_command(
    *,
    docker_bin: str,
    container_name: str,
    image: str,
    exec_dir: Path,
    container_command: List[str],
    container_uid: int = DEFAULT_CONTAINER_UID,
    container_gid: int = DEFAULT_CONTAINER_GID,
) -> List[str]:
    _validate_resource_limits(
        DEFAULT_MEMORY_LIMIT,
        DEFAULT_MEMORY_SWAP,
        DEFAULT_CPU_LIMIT,
        DEFAULT_PIDS_LIMIT,
    )
    user_spec = f"{container_uid}:{container_gid}"
    workspace_tmpfs = _build_tmpfs_spec(
        "/workspace", DEFAULT_WORKSPACE_TMPFS_SIZE, container_uid, container_gid
    )
    tmp_tmpfs = _build_tmpfs_spec(
        "/tmp", DEFAULT_TMPFS_SIZE, container_uid, container_gid
    )

    cmd: List[str] = [
        docker_bin,
        "run",
        "--rm",
        "--init",
        "--name",
        container_name,
        "--pull=never",
        "--network=none",
        "--read-only",
        "--user",
        user_spec,
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges:true",
        f"--memory={DEFAULT_MEMORY_LIMIT}",
        f"--memory-swap={DEFAULT_MEMORY_SWAP}",
        f"--cpus={DEFAULT_CPU_LIMIT}",
        f"--pids-limit={DEFAULT_PIDS_LIMIT}",
        "--tmpfs",
        workspace_tmpfs,
        "--tmpfs",
        tmp_tmpfs,
        "-v",
        f"{exec_dir.resolve()}:/input:ro",
        "-w",
        "/workspace",
    ]

    for env_item in _CONTAINER_SAFE_ENV:
        cmd.extend(["-e", env_item])

    cmd.append(image)
    cmd.extend(["python", "-c", _STAGE_AND_EXEC_BOOTSTRAP, *container_command])
    return cmd


def _cleanup_container(
    docker_bin: str,
    container_name: str,
    docker_env: Dict[str, str],
) -> None:
    """Best-effort forced removal of a timed-out, overflowed, or failed container."""
    try:
        subprocess.run(
            [docker_bin, "rm", "-f", container_name],
            capture_output=True,
            text=True,
            timeout=DOCKER_CLEANUP_TIMEOUT,
            env=docker_env,
            shell=False,
        )
    except (subprocess.TimeoutExpired, OSError):
        pass


def _kill_and_reap_process(
    proc: subprocess.Popen[bytes],
    reap_timeout: float = DOCKER_CLEANUP_TIMEOUT,
) -> None:
    """Force-terminate and reap a subprocess with a bounded wait timeout."""
    try:
        proc.kill()
    except OSError:
        pass
    try:
        proc.wait(timeout=reap_timeout)
    except (subprocess.TimeoutExpired, OSError):
        pass


def _is_docker_infra_error(returncode: int, stdout: str, stderr: str) -> bool:
    """
    Distinguish Docker/OCI infrastructure errors from user-program exits (126/127)
    using actual runtime diagnostic text in stderr.
    """
    if returncode not in DOCKER_INFRA_EXIT_CODES:
        return False

    lowered_err = stderr.lower()
    if any(marker in lowered_err for marker in _DOCKER_DIAGNOSTIC_MARKERS):
        return True

    if returncode == 125 and not stdout and bool(stderr):
        return True

    return False


def _run_bounded_docker_process(
    *,
    docker_cmd: List[str],
    docker_bin: str,
    container_name: str,
    docker_env: Dict[str, str],
    timeout: int,
    max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES,
) -> Dict[str, object]:
    """
    Execute `docker run` with concurrent stdout/stderr readers enforcing a strict
    combined byte limit and deadline.
    """
    try:
        proc = subprocess.Popen(
            docker_cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
            env=docker_env,
            shell=False,
        )
    except Exception as exc:
        _cleanup_container(docker_bin, container_name, docker_env)
        return _error_result(str(exc))

    stdout_buf = bytearray()
    stderr_buf = bytearray()
    lock = threading.Lock()
    cleanup_lock = threading.Lock()
    cleanup_done = False
    total_bytes = 0
    overflow_event = threading.Event()

    def _ensure_container_cleaned_up() -> None:
        nonlocal cleanup_done
        with cleanup_lock:
            if cleanup_done:
                return
            cleanup_done = True
        _cleanup_container(docker_bin, container_name, docker_env)

    def _drain_stream(stream: Optional[object], target_buf: bytearray) -> None:
        nonlocal total_bytes
        if stream is None:
            return
        read_fn = getattr(stream, "read", None)
        if read_fn is None:
            return
        while True:
            chunk = read_fn(OUTPUT_READ_CHUNK_BYTES)
            if not chunk:
                break
            if isinstance(chunk, str):
                chunk = chunk.encode("utf-8", errors="replace")
            exceeded = False
            with lock:
                remaining = max_output_bytes - total_bytes
                if remaining > 0:
                    take = chunk[:remaining]
                    target_buf.extend(take)
                    total_bytes += len(take)
                    if len(chunk) > len(take):
                        exceeded = True
                else:
                    exceeded = True
            if exceeded:
                overflow_event.set()
                try:
                    proc.kill()
                except Exception:
                    pass
                # Immediately remove the container so lingering pipes unblock without waiting for timeout.
                _ensure_container_cleaned_up()
                break

    t_out = threading.Thread(target=_drain_stream, args=(proc.stdout, stdout_buf), daemon=True)
    t_err = threading.Thread(target=_drain_stream, args=(proc.stderr, stderr_buf), daemon=True)
    t_out.start()
    t_err.start()

    deadline = time.monotonic() + float(timeout)
    timed_out = False

    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_and_reap_process(proc)
        _ensure_container_cleaned_up()
    except Exception as exc:
        _kill_and_reap_process(proc)
        _ensure_container_cleaned_up()
        t_out.join(timeout=1.0)
        t_err.join(timeout=1.0)
        return _error_result(str(exc))

    if overflow_event.is_set() or timed_out:
        _kill_and_reap_process(proc)
        _ensure_container_cleaned_up()
        t_out.join(timeout=1.0)
        t_err.join(timeout=1.0)
    else:
        remaining_time = max(0.5, deadline - time.monotonic())
        t_out.join(timeout=remaining_time)
        remaining_time = max(0.5, deadline - time.monotonic())
        t_err.join(timeout=remaining_time)

    if overflow_event.is_set():
        _kill_and_reap_process(proc)
        _ensure_container_cleaned_up()
        out_text = bytes(stdout_buf).decode("utf-8", errors="replace").strip()
        err_text = bytes(stderr_buf).decode("utf-8", errors="replace").strip()
        notice = (
            f"[Output truncated: combined stdout/stderr exceeded "
            f"{max_output_bytes} bytes limit; execution terminated.]"
        )
        combined_err = f"{err_text}\n{notice}".strip() if err_text else notice
        return {
            "status": "error",
            "output": out_text if out_text else None,
            "errors": combined_err,
            "returncode": -1,
        }

    if timed_out or t_out.is_alive() or t_err.is_alive():
        _kill_and_reap_process(proc)
        _ensure_container_cleaned_up()
        return {
            "status": "timeout",
            "output": None,
            "errors": f"Execution timed out after {timeout} seconds.",
            "returncode": -1,
        }

    stdout = bytes(stdout_buf).decode("utf-8", errors="replace").strip()
    stderr = bytes(stderr_buf).decode("utf-8", errors="replace").strip()
    rc = proc.returncode if proc.returncode is not None else -1

    if _is_docker_infra_error(rc, stdout, stderr):
        detail = stderr or stdout or f"Docker infrastructure error (exit {rc})."
        return {
            "status": "error",
            "output": stdout if stdout else None,
            "errors": f"Docker execution error (exit {rc}): {detail}",
            "returncode": rc,
        }

    return {
        "status": "success" if rc == 0 else "failed",
        "output": stdout if stdout else "No output.",
        "errors": stderr if stderr else None,
        "returncode": rc,
    }


def run_in_sandbox(
    code: str = "",
    command: Optional[list[str]] = None,
    timeout: int = 10,
    working_dir: Optional[str] = None,
) -> Dict[str, object]:
    """
    Execute Python code or a command inside an isolated, fail-closed Docker container.

    Never falls back to host subprocess execution if Docker or the sandbox image
    is unavailable.
    """
    if not working_dir and (not code or not code.strip()) and not command:
        return _error_result("No code, working directory, or command provided.")

    if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout <= 0:
        return _error_result("Invalid timeout value.")

    temp_dir: Optional[tempfile.TemporaryDirectory[str]] = None
    exec_dir: Optional[Path] = None
    has_main_file = False
    container_uid, container_gid = _resolve_container_uid_gid()

    try:
        if working_dir:
            raw_wd = str(working_dir)
            if raw_wd.startswith(("\\\\", "//")):
                return _error_result("UNC/network working directory is not allowed.")
            exec_dir = Path(working_dir).resolve()
            if not exec_dir.exists() or not exec_dir.is_dir():
                return _error_result(f"Working directory does not exist: {exec_dir}")
            exec_dir_str = str(exec_dir)
            is_valid_win_drive = bool(re.match(r"^[A-Za-z]:[^:]*$", exec_dir_str))
            if ":" in exec_dir_str and not is_valid_win_drive:
                return _error_result("Working directory path contains unsafe ':' character for bind mount.")
        else:
            temp_dir = tempfile.TemporaryDirectory(prefix="securecode_sandbox_")
            exec_dir = Path(temp_dir.name)
            main_file: Optional[Path] = None

            if code and code.strip():
                main_file = exec_dir / "main.py"
                main_file.write_text(code, encoding="utf-8", newline="\n")
                has_main_file = True
            elif command is None:
                return _error_result("No code provided for sandbox execution.")

            _secure_auto_temp_permissions(
                exec_dir=exec_dir,
                main_file=main_file,
                container_uid=container_uid,
                container_gid=container_gid,
            )

        container_command, cmd_err = _translate_container_command(
            command=command,
            exec_dir=exec_dir,
            has_main_file=has_main_file,
        )
        if cmd_err or not container_command:
            return _error_result(cmd_err or "Invalid container command.")

        try:
            image = _get_sandbox_image()
        except ValueError as exc:
            return _error_result(str(exc))

        docker_env = _sanitized_host_env()
        docker_bin, preflight_err = _verify_docker_ready(image=image, docker_env=docker_env)
        if preflight_err or not docker_bin:
            return _error_result(preflight_err or "Docker sandbox is unavailable.")

        container_name = f"securecode-sbx-{uuid.uuid4().hex[:12]}"
        docker_cmd = _build_docker_run_command(
            docker_bin=docker_bin,
            container_name=container_name,
            image=image,
            exec_dir=exec_dir,
            container_command=container_command,
            container_uid=container_uid,
            container_gid=container_gid,
        )

        return _run_bounded_docker_process(
            docker_cmd=docker_cmd,
            docker_bin=docker_bin,
            container_name=container_name,
            docker_env=docker_env,
            timeout=timeout,
            max_output_bytes=DEFAULT_MAX_OUTPUT_BYTES,
        )

    except Exception as exc:
        return _error_result(str(exc))

    finally:
        if temp_dir is not None:
            try:
                temp_dir.cleanup()
            except Exception:
                pass
