import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from utils.dependency_manager import dependency_summary


_ALLOWED_TOOL_ENV_VARS = (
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
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "VIRTUAL_ENV",
    "CONDA_PREFIX",
)

_PYLINT_LINE_RE = re.compile(r":(\d+):(\d+):\s*([A-Z]\d+)\s*(?:\(([^)]+)\))?:\s*(.+)")
_PYLINT_LINE_LEGACY_RE = re.compile(r":(\d+):\d+:\s*([A-Z]\d+):\s*(.+)")
_PYLINT_IMPORT_RULE_CODES = {"E0401", "F0401"}

_LOCAL_SEMGREP_FALLBACK_RULES = """rules:
  - id: python.security.avoid-eval
    patterns:
      - pattern: eval(...)
    message: Avoid eval() on untrusted input.
    languages: [python]
    severity: ERROR
  - id: python.security.avoid-exec
    patterns:
      - pattern: exec(...)
    message: Avoid exec() on untrusted input.
    languages: [python]
    severity: ERROR
  - id: python.security.subprocess-shell-true
    patterns:
      - pattern: subprocess.$FUNC(..., shell=True, ...)
    message: Avoid shell=True in subprocess calls.
    languages: [python]
    severity: WARNING
  - id: python.security.pickle-loads
    patterns:
      - pattern: pickle.loads(...)
    message: Deserializing untrusted data with pickle.loads is unsafe.
    languages: [python]
    severity: WARNING
"""


def _sanitized_tool_env() -> Dict[str, str]:
    """
    Build a controlled environment for static analyzer subprocesses so host secrets
    such as GROQ_API_KEY and injection vars like PYTHONPATH/PYTHONSTARTUP are omitted.
    """
    env = {
        key: os.environ[key]
        for key in _ALLOWED_TOOL_ENV_VARS
        if key in os.environ and os.environ[key] != ""
    }
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _run_command(
    command: list[str],
    timeout: int = 30,
    cwd: Optional[str] = None,
    input_text: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """
    Run a static analyzer subprocess safely with shell=False and sanitized environment.
    """
    safe_env = env if env is not None else _sanitized_tool_env()
    try:
        result = subprocess.run(
            command,
            input=input_text,
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=cwd,
            env=safe_env,
            shell=False,
        )
        return {
            "ok": True,
            "returncode": result.returncode,
            "stdout": (result.stdout or "").strip(),
            "stderr": (result.stderr or "").strip(),
        }
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "returncode": -1,
            "stdout": "",
            "stderr": f"Command timed out after {timeout} seconds.",
        }
    except FileNotFoundError as exc:
        return {
            "ok": False,
            "returncode": -1,
            "stdout": "",
            "stderr": f"Command not found: {exc}",
        }
    except Exception as exc:
        return {
            "ok": False,
            "returncode": -1,
            "stdout": "",
            "stderr": str(exc),
        }


def _write_temp_code(temp_dir: str, code: str) -> Path:
    """
    Write code to a temporary `.py` file inside an isolated temp directory.
    """
    file_path = Path(temp_dir) / "target.py"
    file_path.write_text(code, encoding="utf-8", newline="\n")
    return file_path


def _safe_module_command(module_name: str) -> list[str]:
    return [sys.executable, "-m", module_name]


def _normalize_bandit_issue(item: Dict[str, Any]) -> Dict[str, Any]:
    line_no = item.get("line_number")
    col_no = item.get("col_offset")
    rule_id = item.get("test_id", "")
    message = item.get("issue_text", "")
    severity = str(item.get("issue_severity", "UNKNOWN") or "UNKNOWN").upper()
    return {
        "test_id": rule_id,
        "rule_id": rule_id,
        "issue_text": message,
        "message": message,
        "severity": severity,
        "confidence": str(item.get("issue_confidence", "") or "").upper(),
        "line_number": line_no,
        "line": line_no,
        "column": col_no,
        "more_info": item.get("more_info", ""),
    }


def run_bandit(code: str) -> dict:
    """
    Run Bandit security scanner on a Python code string.
    Distinguishes execution failures and malformed JSON from valid zero-issue scans.
    """
    if not code or not code.strip():
        return {"status": "error", "output": "No code provided.", "issues": [], "summary": {}}

    with tempfile.TemporaryDirectory(prefix="securecode_bandit_") as temp_dir:
        temp_file = _write_temp_code(temp_dir, code)

        command = _safe_module_command("bandit") + ["-f", "json", "-q", str(temp_file)]
        result = _run_command(command, timeout=30, cwd=temp_dir)

        if not result["ok"] and "Command not found" in result["stderr"]:
            return {
                "status": "error",
                "output": "Bandit is not installed or not available in this environment.",
                "issues": [],
                "summary": {},
            }

        raw_output = result["stdout"] or result["stderr"]

        if not result["ok"]:
            return {
                "status": "error",
                "output": raw_output or "Bandit execution failed.",
                "issues": [],
                "summary": {},
            }

        # Bandit uses exit code 0 (clean) and 1 (issues found); >1 indicates CLI/runtime failure.
        if result["returncode"] not in (0, 1):
            detail = result["stderr"] or result["stdout"] or f"Bandit exited with code {result['returncode']}."
            return {
                "status": "error",
                "output": detail,
                "issues": [],
                "summary": {},
            }

        stdout_text = (result["stdout"] or "").strip()
        if not stdout_text:
            detail = result["stderr"] or "Bandit produced empty output instead of JSON."
            return {
                "status": "error",
                "output": detail,
                "issues": [],
                "summary": {},
            }

        try:
            payload = json.loads(stdout_text)
        except json.JSONDecodeError as exc:
            err_msg = f"Bandit returned invalid JSON: {exc}"
            if result["stderr"]:
                err_msg = f"{err_msg} ({result['stderr']})"
            return {
                "status": "error",
                "output": err_msg,
                "issues": [],
                "summary": {},
            }

        if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
            return {
                "status": "error",
                "output": "Bandit JSON output is missing the expected 'results' list.",
                "issues": [],
                "summary": {},
            }

        results = payload.get("results", [])
        metrics = payload.get("metrics", {}) or {}
        issues = [_normalize_bandit_issue(item) for item in results if isinstance(item, dict)]

        totals = metrics.get("_totals", {}) if isinstance(metrics, dict) else {}
        summary = {
            "issues_total": len(issues),
            "high": totals.get("SEVERITY.HIGH", sum(1 for i in issues if i["severity"] == "HIGH")),
            "medium": totals.get("SEVERITY.MEDIUM", sum(1 for i in issues if i["severity"] == "MEDIUM")),
            "low": totals.get("SEVERITY.LOW", sum(1 for i in issues if i["severity"] == "LOW")),
        }

        return {
            "status": "success",
            "output": raw_output if raw_output.strip() else "No issues found.",
            "issues": issues,
            "summary": summary,
        }


def _map_pylint_severity(rule: str) -> str:
    if not rule:
        return "UNKNOWN"

    first = rule[0]

    if first in ("C", "R"):
        return "LOW"
    elif first == "W":
        return "MEDIUM"
    elif first == "E":
        return "HIGH"
    elif first == "F":
        return "CRITICAL"
    else:
        return "UNKNOWN"


def _is_dependency_diagnostic(
    *,
    rule: str,
    symbol: str,
    message: str,
    raw_line: str,
    missing_modules: List[str],
) -> bool:
    lowered_msg = message.lower()
    lowered_raw = raw_line.lower()
    lowered_symbol = symbol.lower()

    if (
        rule in _PYLINT_IMPORT_RULE_CODES
        or lowered_symbol == "import-error"
        or "unable to import" in lowered_msg
        or "import-error" in lowered_raw
        or "modulenotfounderror" in lowered_msg
    ):
        return True

    # Only match missing module names inside actual import/module lookup diagnostics,
    # never arbitrary substring matches against prose like 'os' in 'position'.
    if rule == "E0611" or lowered_symbol == "no-name-in-module" or "no module named" in lowered_msg:
        for mod in missing_modules:
            if mod and re.search(rf"(?<![\w.]){re.escape(mod)}(?![\w])", lowered_msg):
                return True

    return False


def _classify_pylint_lines(
    raw_output: str,
    missing_modules: List[str],
) -> Dict[str, List[Dict[str, Any]]]:
    """
    Parse and classify pylint output into structured, deduplicated issues without
    false substring filtering or collapsing distinct findings on the same line.
    """
    normalized_missing = [str(m).strip().lower() for m in (missing_modules or []) if str(m).strip()]

    code_issues: Dict[Tuple[int, Optional[int], str, str], Dict[str, Any]] = {}
    environment_issues: List[str] = []

    for line in (raw_output or "").splitlines():
        stripped = line.strip()
        if not stripped:
            continue

        if stripped.startswith("Your code has been rated at") or set(stripped) <= {"-", "*"}:
            continue

        line_no: Optional[int] = None
        col_no: Optional[int] = None
        rule = ""
        symbol = ""
        message = stripped

        full_match = _PYLINT_LINE_RE.search(stripped)
        if full_match:
            line_no = int(full_match.group(1))
            col_no = int(full_match.group(2))
            rule = full_match.group(3)
            symbol = full_match.group(4) or ""
            message = full_match.group(5).strip()
        else:
            legacy_match = _PYLINT_LINE_LEGACY_RE.search(stripped)
            if legacy_match:
                line_no = int(legacy_match.group(1))
                rule = legacy_match.group(2)
                message = legacy_match.group(3).strip()

        if _is_dependency_diagnostic(
            rule=rule,
            symbol=symbol,
            message=message,
            raw_line=stripped,
            missing_modules=normalized_missing,
        ):
            environment_issues.append(stripped)
            continue

        if line_no is not None and rule:
            dedup_key = (line_no, col_no, rule, message)
            if dedup_key not in code_issues:
                severity = _map_pylint_severity(rule)
                code_issues[dedup_key] = {
                    "line": line_no,
                    "column": col_no,
                    "rule": rule,
                    "rule_id": rule,
                    "symbol": symbol,
                    "severity": severity,
                    "message": message,
                    "raw": stripped,
                }

    return {
        "code_messages": list(code_issues.values()),
        "environment_messages": environment_issues,
    }


def run_pylint(code: str, missing_modules: Optional[List[str]] = None) -> dict:
    """
    Run Pylint on a Python code string.
    Returns structured results including score and separated message categories.
    """
    if not code or not code.strip():
        return {
            "status": "error",
            "output": "No code provided.",
            "messages": [],
            "environment_messages": [],
            "summary": {},
        }

    missing_modules = missing_modules or []

    with tempfile.TemporaryDirectory(prefix="securecode_pylint_") as temp_dir:
        temp_file = _write_temp_code(temp_dir, code)

        command = _safe_module_command("pylint") + [
            str(temp_file),
            "--score=y",
            "--reports=n",
            "--output-format=text",
            "--msg-template={path}:{line}:{column}: {msg_id} ({symbol}): {msg}",
            "--disable=C0114,C0115,C0116",
        ]
        result = _run_command(command, timeout=30, cwd=temp_dir)

        if not result["ok"] and "Command not found" in result["stderr"]:
            return {
                "status": "error",
                "output": "Pylint is not installed or not available in this environment.",
                "messages": [],
                "environment_messages": [],
                "summary": {},
            }

        raw_output = (result["stdout"] or "") + ("\n" + result["stderr"] if result["stderr"] else "")
        raw_output = raw_output.strip()

        if not result["ok"]:
            return {
                "status": "error",
                "output": raw_output or "Pylint execution failed.",
                "messages": [],
                "environment_messages": [],
                "summary": {},
            }

        # Pylint uses bitmask exit codes 0..31 for lint findings; bit 32 indicates fatal/usage error.
        if result["returncode"] >= 32:
            return {
                "status": "error",
                "output": raw_output or f"Pylint exited with fatal code {result['returncode']}.",
                "messages": [],
                "environment_messages": [],
                "summary": {},
            }

        score_match = re.search(r"rated at (-?\d+(?:\.\d+)?)/10", raw_output)
        score = float(score_match.group(1)) if score_match else None

        classified = _classify_pylint_lines(raw_output, missing_modules)
        code_messages = classified["code_messages"]
        environment_messages = classified["environment_messages"]

        filtered_output = "\n".join([msg["raw"] for msg in code_messages]).strip()
        if not filtered_output:
            filtered_output = "No code-quality issues found."

        severity_counts = {
            "LOW": 0,
            "MEDIUM": 0,
            "HIGH": 0,
            "CRITICAL": 0,
        }

        for msg in code_messages:
            sev = msg.get("severity", "UNKNOWN")
            if sev in severity_counts:
                severity_counts[sev] += 1

        summary = {
            "score": score,
            "message_count": len(code_messages) + len(environment_messages),
            "code_message_count": len(code_messages),
            "environment_message_count": len(environment_messages),
            "severity_counts": severity_counts,
        }

        return {
            "status": "success",
            "output": filtered_output,
            "messages": code_messages,
            "environment_messages": environment_messages,
            "summary": summary,
        }


def _resolve_semgrep_config(temp_dir: str, explicit_config: Optional[str] = None) -> Tuple[str, Optional[str]]:
    """
    Resolve an offline/local Semgrep configuration without falling back to `--config=auto`.
    Checks explicit config, SECURECODE_SEMGREP_CONFIG, repo-local rules, or writes a
    local fallback Python rules file inside temp_dir.
    """
    candidate = explicit_config or os.environ.get("SECURECODE_SEMGREP_CONFIG", "").strip()
    if candidate:
        if candidate.lower() == "auto":
            return "", "Remote '--config=auto' is disallowed for offline static analysis."
        candidate_path = Path(candidate)
        if not candidate_path.exists():
            return "", f"Configured Semgrep rules path does not exist: {candidate}"
        return str(candidate_path), None

    for local_name in (".semgrep.yml", ".semgrep.yaml", ".semgrep"):
        local_path = Path(local_name)
        if local_path.exists():
            return str(local_path.resolve()), None

    fallback_rules = Path(temp_dir) / "local_python_rules.yml"
    fallback_rules.write_text(_LOCAL_SEMGREP_FALLBACK_RULES, encoding="utf-8", newline="\n")
    return str(fallback_rules), None


def _normalize_semgrep_finding(item: Dict[str, Any]) -> Dict[str, Any]:
    start = item.get("start") if isinstance(item.get("start"), dict) else {}
    extra = item.get("extra") if isinstance(item.get("extra"), dict) else {}
    rule_id = item.get("check_id", "")
    message = extra.get("message", "") or item.get("message", "")
    severity = str(extra.get("severity", "INFO") or "INFO").upper()
    return {
        "check_id": rule_id,
        "rule_id": rule_id,
        "severity": severity,
        "line": start.get("line"),
        "column": start.get("col"),
        "message": message,
        "raw": item,
    }


def run_semgrep(code: str, config: Optional[str] = None) -> dict:
    """
    Run Semgrep against a temporary `.py` file using an offline/local configuration.
    """
    if not code or not code.strip():
        return {"status": "error", "output": "No code provided.", "findings": [], "summary": {}}

    semgrep_bin = (
        (shutil.which("pysemgrep") or shutil.which("semgrep"))
        if os.name == "nt"
        else shutil.which("semgrep")
    )
    if semgrep_bin is None:
        return {
            "status": "skipped",
            "output": "Semgrep is not installed or not available in this environment.",
            "findings": [],
            "summary": {},
        }

    with tempfile.TemporaryDirectory(prefix="securecode_semgrep_") as temp_dir:
        config_arg, config_err = _resolve_semgrep_config(temp_dir, explicit_config=config)
        if config_err or not config_arg:
            return {
                "status": "error",
                "output": config_err or "Invalid Semgrep configuration.",
                "findings": [],
                "summary": {},
            }

        temp_file = _write_temp_code(temp_dir, code)
        command = [
            semgrep_bin,
            "--config",
            config_arg,
            "--disable-version-check",
            "--metrics=off",
            "--no-git-ignore",
            "--json",
            str(temp_file),
        ]
        result = _run_command(command, timeout=30, cwd=temp_dir)

        if not result["ok"]:
            return {
                "status": "error",
                "output": result["stderr"] or "Semgrep execution failed.",
                "findings": [],
                "summary": {},
            }

        if result["returncode"] not in (0, 1):
            detail = result["stderr"] or result["stdout"] or f"Semgrep exited with code {result['returncode']}."
            return {
                "status": "error",
                "output": detail,
                "findings": [],
                "summary": {},
            }

        stdout_text = (result["stdout"] or "").strip()
        if not stdout_text:
            detail = result["stderr"] or "Semgrep produced empty output instead of JSON."
            return {
                "status": "error",
                "output": detail,
                "findings": [],
                "summary": {},
            }

        try:
            payload = json.loads(stdout_text)
        except json.JSONDecodeError as exc:
            err_msg = f"Semgrep returned invalid JSON: {exc}"
            if result["stderr"]:
                err_msg = f"{err_msg} ({result['stderr']})"
            return {
                "status": "error",
                "output": err_msg,
                "findings": [],
                "summary": {},
            }

        if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
            return {
                "status": "error",
                "output": "Semgrep JSON output is missing the expected 'results' list.",
                "findings": [],
                "summary": {},
            }

        semgrep_errors = payload.get("errors", []) or []
        raw_findings = payload.get("results", [])
        if semgrep_errors and not raw_findings and result["returncode"] != 0:
            return {
                "status": "error",
                "output": str(semgrep_errors),
                "findings": [],
                "summary": {},
            }

        findings = [
            _normalize_semgrep_finding(item)
            for item in raw_findings
            if isinstance(item, dict)
        ]
        return {
            "status": "success",
            "output": stdout_text if stdout_text else "No issues found.",
            "findings": findings,
            "summary": {"findings_total": len(findings)},
        }


def run_full_analysis(code: str, dep_report: Optional[Dict[str, Any]] = None) -> dict:
    """
    Run static analysis safely with dependency awareness.
    Accepts an optional precomputed dependency report to avoid duplicate scanning.
    """
    resolved_dep_report = dep_report if dep_report is not None else dependency_summary(code)
    missing_modules = resolved_dep_report.get("missing_modules", []) or []

    analysis_result: Dict[str, Any] = {
        "dependencies": resolved_dep_report,
    }

    try:
        analysis_result["bandit"] = run_bandit(code)
    except Exception as exc:
        analysis_result["bandit"] = {
            "status": "error",
            "output": str(exc),
            "issues": [],
            "summary": {},
        }

    try:
        analysis_result["pylint"] = run_pylint(code, missing_modules=missing_modules)
    except Exception as exc:
        analysis_result["pylint"] = {
            "status": "error",
            "output": str(exc),
            "messages": [],
            "environment_messages": [],
            "summary": {},
        }

    try:
        analysis_result["semgrep"] = run_semgrep(code)
    except Exception as exc:
        analysis_result["semgrep"] = {
            "status": "error",
            "output": str(exc),
            "findings": [],
            "summary": {},
        }

    bandit_status = analysis_result["bandit"].get("status", "error")
    pylint_status = analysis_result["pylint"].get("status", "error")
    semgrep_status = analysis_result["semgrep"].get("status", "error")
    tool_statuses = {
        "bandit": bandit_status,
        "pylint": pylint_status,
        "semgrep": semgrep_status,
    }

    if all(st == "success" for st in tool_statuses.values()):
        analysis_status = "success"
    elif any(st == "success" for st in tool_statuses.values()):
        analysis_status = "partial"
    else:
        analysis_status = "error"

    bandit_issues = analysis_result.get("bandit", {}).get("summary", {}).get("issues_total", 0) or 0
    semgrep_findings = analysis_result.get("semgrep", {}).get("summary", {}).get("findings_total", 0) or 0
    pylint_score = analysis_result.get("pylint", {}).get("summary", {}).get("score", None)
    dependency_missing_count = len(resolved_dep_report.get("missing_modules", []) or [])
    pylint_code_issues = analysis_result.get("pylint", {}).get("summary", {}).get("code_message_count", 0) or 0

    analysis_result["summary"] = {
        "bandit_issues": int(bandit_issues),
        "semgrep_findings": int(semgrep_findings),
        "pylint_issues": int(pylint_code_issues),
        "pylint_score": pylint_score,
        "dependency_missing_count": dependency_missing_count,
        "total_static_issues": int(bandit_issues) + int(semgrep_findings) + int(pylint_code_issues),
        "analysis_status": analysis_status,
        "tool_statuses": tool_statuses,
    }

    return analysis_result