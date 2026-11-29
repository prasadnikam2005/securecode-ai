from __future__ import annotations

from typing import Dict

from utils.sandbox import run_in_sandbox

_VALID_SANDBOX_STATUSES = {"success", "failed", "timeout", "error"}


def run_code_safely(code: str, timeout: int = 10) -> Dict[str, object]:
    """
    Execute Python code safely using the centralized Docker sandbox.

    Preserves status, stdout, stderr, and exit code without ever converting sandbox
    errors into successful execution or falling back to host execution.
    """
    try:
        result = run_in_sandbox(code=code, timeout=timeout)
    except Exception as exc:
        return {
            "status": "error",
            "output": None,
            "errors": f"Sandbox execution failed: {exc}",
            "returncode": -1,
        }

    if not isinstance(result, dict):
        return {
            "status": "error",
            "output": None,
            "errors": "Sandbox returned an invalid result payload.",
            "returncode": -1,
        }

    raw_status = str(result.get("status") or "").strip().lower()
    returncode = result.get("returncode")
    if not isinstance(returncode, int) or isinstance(returncode, bool):
        returncode = 0 if raw_status == "success" else -1

    if raw_status not in _VALID_SANDBOX_STATUSES:
        status = "error"
    elif raw_status == "success" and returncode != 0:
        status = "failed"
    else:
        status = raw_status

    errors = result.get("errors")
    if status == "error" and not errors:
        errors = "Sandbox execution failed without diagnostic details."

    return {
        "status": status,
        "output": result.get("output"),
        "errors": errors,
        "returncode": returncode,
    }