import os
import re
from typing import Any, Dict, List, Optional, Tuple

import streamlit as st

from modules.pipeline import run_pipeline_as_dict
from utils.dependency_policy import DependencyMode

_STATUS_BANNERS: Dict[str, Tuple[str, str]] = {
    "success": ("success", "Pipeline completed: all security, execution, and test checks passed."),
    "partial_success": ("warning", "Pipeline completed with warnings: checks skipped or candidate fix remains unverified."),
    "dependency_blocked": ("warning", "Code was NOT executed: missing third-party dependencies are not ready under policy."),
    "sandbox_unavailable": ("error", "Docker sandbox is unavailable. Untrusted code was NOT executed on the host."),
    "static_analysis_failed": ("error", "Static analysis failed across analyzers; review analyzer diagnostics below."),
    "execution_failed": ("error", "Code ran in the Docker sandbox and failed with a runtime error."),
    "test_failed": ("error", "Generated pytest checks failed or errored; runtime fixes remain unverified."),
    "timeout": ("error", "Sandbox execution or pytest timed out before completing."),
    "empty": ("info", "No input provided. Nothing was executed."),
    "error": ("error", "Pipeline could not complete verification. Review the error summary below."),
}

_FIX_STATUS_LABELS: Dict[str, str] = {
    "not_needed": "No runtime fix needed",
    "suggested_unverified": "Suggested by AI debugger only (NOT executed or verified)",
    "suggested_failed_execution": "Suggested fix ran in sandbox and FAILED (NOT verified; original code preserved)",
    "executed_pending_tests": "Passed initial sandbox run; awaiting pytest verification (NOT verified yet)",
    "executed_ambiguous_unverified": "Ran without crashing, but boundary semantics are ambiguous without a user contract (UNVERIFIED; original code preserved)",
    "executed_failed_tests": "Passed sandbox run, but FAILED pytest verification (NOT verified; original code preserved)",
    "rejected_empty_fix": "Candidate fix rejected (empty output); original code preserved",
    "rejected_invalid_syntax": "Candidate fix rejected (invalid syntax); original code preserved",
    "rejected_missing_dependencies": "Candidate fix rejected (introduced missing dependencies); original code preserved",
    "llm_error": "AI fix generation failed (LLM error, NOT a code execution failure)",
    "fix_error": "Fix proposal step failed before verification",
    "verified_by_execution": "Verified: passed both sandbox execution and pytest suite",
}

_SECRET_PATTERNS = (
    re.compile(r"gsk_[A-Za-z0-9_\-]{6,}"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{12,}"),
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]+"),
    re.compile(r"(?i)(groq_api_key\s*=\s*)[^\s\"'`]+"),
)
_USER_PATH_PATTERNS = (
    re.compile(r"[A-Za-z]:\\Users\\[^\\/\s\"']+"),
    re.compile(r"/(?:home|Users)/[^/\s\"']+"),
)


def sanitize_ui_text(text: Any) -> str:
    """Redact API keys, tokens, and host home-directory paths from UI strings."""
    cleaned = str(text or "")
    if not cleaned:
        return ""
    env_key = os.getenv("GROQ_API_KEY", "").strip()
    if env_key and len(env_key) >= 6:
        cleaned = cleaned.replace(env_key, "[REDACTED]")
    for pat in _SECRET_PATTERNS:
        if pat.groups:
            cleaned = pat.sub(r"\1[REDACTED]", cleaned)
        else:
            cleaned = pat.sub("[REDACTED]", cleaned)
    for path_pat in _USER_PATH_PATTERNS:
        cleaned = path_pat.sub("<HOME>", cleaned)
    return cleaned


def _sanitize_payload(value: Any) -> Any:
    """Recursively sanitize secret values inside rendered report dictionaries/lists."""
    if isinstance(value, str):
        return sanitize_ui_text(value)
    if isinstance(value, list):
        return [_sanitize_payload(item) for item in value]
    if isinstance(value, dict):
        return {k: _sanitize_payload(v) for k, v in value.items()}
    return value


def summarize_error_for_display(raw_error: Any, max_chars: int = 220) -> Tuple[str, str]:
    """
    Return `(concise_headline, sanitized_full_detail)` while keeping multi-line
    Python tracebacks out of default banners.
    """
    sanitized = sanitize_ui_text(raw_error).strip()
    if not sanitized:
        return "", ""
    lines = [ln.strip() for ln in sanitized.splitlines() if ln.strip()]
    if "Traceback (most recent call last):" in sanitized and lines:
        headline = lines[-1]
    else:
        headline = lines[0] if lines else sanitized
    if len(headline) > max_chars:
        headline = headline[: max_chars - 3].rstrip() + "..."
    return headline, sanitized


def describe_fix_verification(fix_verification: Optional[Dict[str, Any]]) -> str:
    """Return a concise, honest human-readable description of fix verification state."""
    fv = fix_verification or {}
    raw_status = str(fv.get("status") or "not_needed").strip()
    verified = bool(fv.get("verified", False))
    if verified and raw_status == "verified_by_execution":
        return _FIX_STATUS_LABELS["verified_by_execution"]
    if raw_status in _FIX_STATUS_LABELS:
        label = _FIX_STATUS_LABELS[raw_status]
        if verified and raw_status != "verified_by_execution":
            return f"{label} (unverified status check)"
        return label
    return f"Fix status: {raw_status} (verified={verified})"


def _did_code_execute(report: Dict[str, Any]) -> bool:
    meta_status = str((report.get("meta", {}) or {}).get("status", "")).lower()
    if meta_status in {"dependency_blocked", "sandbox_unavailable", "empty"}:
        return False
    exec_data = report.get("execution", {}) or {}
    exec_status = str(exec_data.get("status", "")).lower()
    if exec_status in {"skipped", "unavailable", ""}:
        return False
    if meta_status == "error" and exec_data.get("returncode") in (-1, None):
        return False
    return True


def classify_status_banner(
    status: str, report: Optional[Dict[str, Any]] = None
) -> Tuple[str, str]:
    """Return `(streamlit_level, message)` reflecting real pipeline outcome."""
    normalized = str(status or "").strip().lower()
    if normalized == "error" and isinstance(report, dict):
        exec_err = str((report.get("execution", {}) or {}).get("errors", "") or "").lower()
        llm_data = report.get("llm", {}) or {}
        gen_err = str((llm_data.get("generation", {}) or {}).get("error", "") or "")
        notes_text = " ".join(str(n) for n in ((report.get("meta", {}) or {}).get("notes", []) or [])).lower()
        if "syntax" in exec_err or "syntax" in notes_text:
            return (
                "error",
                "Invalid Python syntax: code was NOT executed. Fix the syntax error and rerun.",
            )
        if gen_err or (
            isinstance(llm_data.get("generation"), dict)
            and llm_data["generation"].get("ok") is False
            and str((report.get("meta", {}) or {}).get("input_mode", "")) == "text_prompt"
        ):
            return (
                "error",
                "AI/LLM code generation failed (code was NOT executed). Review AI service guidance below.",
            )
        if "ocr" in notes_text or "image" in notes_text or "tesseract" in notes_text:
            return (
                "error",
                "Image OCR extraction failed: code was NOT executed. Review OCR guidance below.",
            )
    return _STATUS_BANNERS.get(
        normalized, ("error", f"Pipeline finished with status: {status or 'unknown'}.")
    )


def build_user_error_hints(report: Dict[str, Any]) -> List[str]:
    """Extract actionable, secret-safe troubleshooting hints from pipeline results."""
    hints: List[str] = []
    meta = report.get("meta", {}) or {}
    meta_status = str(meta.get("status", "")).lower()
    notes = [sanitize_ui_text(n) for n in (meta.get("notes", []) or [])]
    llm_data = report.get("llm", {}) or {}
    gen_block = llm_data.get("generation", {}) or {}
    debug_block = llm_data.get("debug", {}) or {}
    gen_err = sanitize_ui_text(gen_block.get("error", "") or "")
    debug_err = sanitize_ui_text(debug_block.get("error", "") or "")
    exec_data = report.get("execution", {}) or {}
    exec_err = sanitize_ui_text(exec_data.get("errors", "") or "")
    exec_out = sanitize_ui_text(exec_data.get("output", "") or "")
    pytest_err = sanitize_ui_text((report.get("pytest", {}) or {}).get("errors", "") or "")
    combined = "\n".join([*notes, gen_err, debug_err, exec_err, exec_out, pytest_err]).lower()

    if meta_status == "empty":
        hints.append("No code, prompt, or image was supplied; code was NOT executed.")
        return hints

    if "syntax" in exec_err.lower() or "syntaxerror" in combined:
        headline, _ = summarize_error_for_display(exec_err or "Invalid Python syntax.")
        hints.append(
            f"Syntax Error (code was NOT executed): {headline}. Fix the syntax issue and rerun."
        )

    # AI / LLM failures separated clearly from sandbox runtime execution failures
    llm_failed_msgs = [msg for msg in (gen_err, debug_err) if msg]
    if llm_failed_msgs or "groq_api_key" in combined or "rate limit" in combined or "429" in combined:
        if "groq_api_key" in combined or "placeholder" in combined or "authentication" in combined:
            hints.append(
                "AI/LLM Authentication Error (NOT a code execution failure): Configure a valid GROQ_API_KEY in `.env` or environment variables."
            )
        elif "rate limit" in combined or "429" in combined:
            hints.append(
                "AI/LLM Rate Limit (NOT a code execution failure): Wait briefly and retry the request."
            )
        elif "timed out" in " ".join(llm_failed_msgs).lower() or "timeout" in " ".join(llm_failed_msgs).lower():
            hints.append(
                "AI/LLM Timeout (NOT a code execution failure): The model request timed out; retry with a shorter prompt or check connectivity."
            )
        elif llm_failed_msgs:
            headline, _ = summarize_error_for_display(llm_failed_msgs[0])
            hints.append(f"AI/LLM Service Error (NOT a code execution failure): {headline}")

    if "docker" in combined or "pull=never" in combined or meta_status == "sandbox_unavailable":
        hints.append(
            "Docker Sandbox Unavailable (code was NOT executed): Ensure Docker Desktop / daemon is running and `securecode-sandbox:latest` is built via `Dockerfile.sandbox`."
        )
    if (
        meta_status == "timeout"
        or "timed out" in exec_err.lower()
        or "timed out" in pytest_err.lower()
    ):
        hints.append(
            "Execution Timeout: Check for infinite loops or blocking I/O; sandbox execution enforces strict wall-clock limits."
        )
    if "output truncated" in combined or "output limit" in combined:
        hints.append(
            "Output Limit Exceeded: Sandbox output exceeded the safety size limit and was truncated."
        )
    if "missing dependencies" in combined or meta_status == "dependency_blocked":
        install_cmd = sanitize_ui_text((report.get("analysis", {}) or {}).get("install_command", "") or "")
        if install_cmd:
            hints.append(
                f"Execution Skipped (Missing Dependencies): Policy blocked execution. Review packages if needed: `{install_cmd}`"
            )
        else:
            hints.append(
                "Execution Skipped (Missing Dependencies): Required third-party packages are not available in the sandbox."
            )
    if meta_status == "execution_failed" and exec_err:
        headline, _ = summarize_error_for_display(exec_err)
        hints.append(
            f"Sandbox Runtime Error: Code executed in the container and failed with `{headline}`."
        )
    if meta_status == "test_failed":
        hints.append(
            "Pytest Verification Failed: Generated tests failed or errored; any candidate runtime fix stays unverified."
        )
    if "corrupt" in combined or "unsupported image" in combined or "tesseract" in combined:
        hints.append(
            "OCR Input Error (code was NOT executed): Upload a valid PNG/JPG/WEBP/BMP/TIFF screenshot and ensure Tesseract OCR is installed."
        )
    if (
        "indentation could not be reconstructed" in combined
        or "low ocr confidence" in combined
        or "verify indentation" in combined
    ):
        hints.append(
            "OCR formatting warning: indentation or characters could not be reconstructed with high confidence; review extracted code carefully before running."
        )

    return hints


st.set_page_config(
    page_title="SecureCode AI - MyWebride",
    page_icon="🔐",
    layout="wide",
)

st.title("🔐 SecureCode AI")
st.caption(
    "Multimodal LLM-Driven Secure Code Synthesis, Debugging, Testing, and Analysis Framework"
)

st.sidebar.header("Input Mode")
mode = st.sidebar.radio(
    "Choose input type",
    ["Text Prompt", "Paste Code", "Image Upload"],
    index=0,
)

policy_choice = st.sidebar.selectbox(
    "Dependency Policy",
    ["fallback", "strict"],
    index=0,
    help="`fallback` attempts a standard-library rewrite when packages are missing; `strict` stops immediately.",
)

st.sidebar.markdown("---")
st.sidebar.markdown("### Pipeline")
st.sidebar.write("1. Route input")
st.sidebar.write("2. Generate or analyze code")
st.sidebar.write("3. Check dependencies & policy")
st.sidebar.write("4. Run static analysis")
st.sidebar.write("5. Run Docker sandbox execution")
st.sidebar.write("6. Debug & verify runtime fixes")
st.sidebar.write("7. Generate and run tests")
st.sidebar.write("8. Build unified report")

if "active_mode" not in st.session_state:
    st.session_state["active_mode"] = mode
elif st.session_state["active_mode"] != mode:
    st.session_state.pop("last_report", None)
    st.session_state.pop("last_run_error", None)
    st.session_state["active_mode"] = mode

text_prompt = ""
code_input = ""
image_input = None

if mode == "Text Prompt":
    st.subheader("Text Prompt Input")
    text_prompt = st.text_area(
        "Describe what you want to build:",
        height=140,
        placeholder="Example: Create a password hashing function using hashlib",
    )

elif mode == "Paste Code":
    st.subheader("Paste Code Input")
    code_input = st.text_area(
        "Paste your Python code here:",
        height=220,
        placeholder="Paste code to analyze, debug, or test...",
    )

elif mode == "Image Upload":
    st.subheader("Image Upload Input")
    image_input = st.file_uploader(
        "Upload a screenshot of code",
        type=["png", "jpg", "jpeg", "webp", "bmp", "tiff"],
    )

st.markdown("---")

run_button = st.button("🚀 Run SecureCode Pipeline", type="primary")


def _render_metrics(summary: dict) -> None:
    col1, col2, col3, col4 = st.columns(4)

    col1.metric("Static Issues", summary.get("total_static_issues", 0))
    col2.metric("Bandit Issues", summary.get("bandit_issues", 0))
    col3.metric("Semgrep Findings", summary.get("semgrep_findings", 0))

    pylint_score = summary.get("pylint_score", None)
    col4.metric(
        "Pylint Score",
        "N/A" if pylint_score is None else f"{pylint_score}/10",
    )

    col5, col6, col7, col8 = st.columns(4)
    col5.metric("Pytest Passed", summary.get("pytest_passed", 0))
    col6.metric("Pytest Failed", summary.get("pytest_failed", 0))
    col7.metric("Pytest Skipped", summary.get("pytest_skipped", 0))
    col8.metric("Pytest Errors", summary.get("pytest_errors", 0))

    dep_col1, dep_col2 = st.columns(2)
    dep_col1.metric("Missing Dependencies", summary.get("dependency_missing_count", 0))
    dep_col2.metric("Static Analysis Status", str(summary.get("analysis_status", "unknown")))


if run_button:
    if mode == "Text Prompt" and not text_prompt.strip():
        st.session_state.pop("last_report", None)
        st.warning("Please enter a prompt.")
        st.stop()

    if mode == "Paste Code" and not code_input.strip():
        st.session_state.pop("last_report", None)
        st.warning("Please paste some code.")
        st.stop()

    if mode == "Image Upload" and image_input is None:
        st.session_state.pop("last_report", None)
        st.warning("Please upload an image.")
        st.stop()

    with st.spinner("Running pipeline..."):
        try:
            report = run_pipeline_as_dict(
                text_prompt=text_prompt,
                code_input=code_input,
                image_input=image_input,
                dependency_mode=DependencyMode(policy_choice),
            )
            st.session_state["last_report"] = _sanitize_payload(report)
            st.session_state.pop("last_run_error", None)
        except Exception as exc:
            st.session_state.pop("last_report", None)
            headline, detail = summarize_error_for_display(str(exc))
            st.session_state["last_run_error"] = {
                "headline": headline or "Unexpected pipeline error.",
                "detail": detail,
            }

run_error = st.session_state.get("last_run_error")
if run_error:
    st.error(f"Pipeline execution stopped unexpectedly (code was not verified): {run_error['headline']}")
    if run_error.get("detail") and run_error["detail"] != run_error["headline"]:
        with st.expander("Technical Error Details", expanded=False):
            st.code(run_error["detail"], language="text")

report = st.session_state.get("last_report")

input_mode = report.get("meta", {}).get("input_mode", "") if report else ""
is_prompt_mode = input_mode == "text_prompt"
is_code_mode = input_mode == "code_input"

if report:
    meta = report.get("meta", {})
    code_data = report.get("code", {})
    llm_data = report.get("llm", {})
    analysis_data = report.get("analysis", {})
    execution_data = report.get("execution", {})
    pytest_data = report.get("pytest", {})
    summary = analysis_data.get("summary", {})
    dependencies = analysis_data.get("dependencies", {})
    dep_decision = analysis_data.get("dependency_decision", {})
    fix_verification = llm_data.get("fix_verification", {})
    bug_explanation = llm_data.get("bug_explanation", "")

    pipeline_status = str(meta.get("status", "") or "")
    banner_level, banner_msg = classify_status_banner(pipeline_status, report)
    getattr(st, banner_level)(banner_msg)

    st.markdown("## Result Overview")

    executed_flag = _did_code_execute(report)
    col1, col2, col3, col4 = st.columns(4)
    with col1:
        st.info(f"Input Mode: **{meta.get('input_mode', 'N/A')}**")
    with col2:
        st.info(f"Pipeline Status: **{pipeline_status or 'N/A'}**")
    with col3:
        st.info(f"Code Executed in Sandbox: **{'Yes' if executed_flag else 'No'}**")
    with col4:
        fix_desc = describe_fix_verification(fix_verification)
        st.info(f"Fix Verification: **{fix_desc}**")

    static_issues_count = int(summary.get("total_static_issues", 0) or 0)
    if static_issues_count > 0 and executed_flag:
        st.warning(
            f"Static analysis reported {static_issues_count} issue(s) (security/style). "
            "Static findings are separate from runtime execution results."
        )

    hints = build_user_error_hints(report)
    if hints:
        for hint in hints:
            st.warning(hint)

    notes = meta.get("notes", [])
    if notes:
        with st.expander("Notes / Pipeline Messages", expanded=False):
            for note in notes:
                st.write(f"- {sanitize_ui_text(note)}")

    st.markdown("## Analysis Summary")
    _render_metrics(summary)

    tab1, tab2, tab3, tab4, tab5, tab6 = st.tabs(
        [
            "Code & Fixes",
            "Static Analysis",
            "Dependencies & Policy",
            "Dynamic Execution",
            "Pytest Results",
            "Debugger & Verification",
        ]
    )

    with tab1:
        original_input = code_data.get("original_input", "")
        generated_code = code_data.get("generated_code", "")
        fixed_code = code_data.get("fixed_code", "")
        final_code = code_data.get("final_code", "")
        generated_tests = code_data.get("generated_tests", "")

        if original_input:
            if is_prompt_mode:
                st.subheader("Original Prompt")
            elif is_code_mode:
                st.subheader("Original Code")
            else:
                st.subheader("Original Input")
            st.code(original_input, language="python" if not is_prompt_mode else "text")

        if generated_code:
            if is_prompt_mode:
                st.subheader("Generated Code")
            elif is_code_mode:
                st.subheader("Analyzed Input Code")
            else:
                st.subheader("Extracted / Routed Code")
            st.code(generated_code, language="python")

        if fixed_code:
            if fix_verification.get("verified", False) and pipeline_status != "test_failed":
                st.subheader("Verified Fixed Code")
            else:
                st.subheader("Auto-Formatted / Policy-Rewritten Code (Unverified)")
            st.code(fixed_code, language="python")

        if final_code and final_code != generated_code and final_code != fixed_code:
            st.subheader("Final Code")
            st.code(final_code, language="python")

        if generated_tests:
            st.subheader("Generated Pytest Suite")
            st.code(generated_tests, language="python")

    with tab2:
        st.subheader("Bandit")
        st.text(analysis_data.get("bandit", "No Bandit output."))

        st.subheader("Pylint")
        st.text(analysis_data.get("pylint", "No Pylint output."))

        st.subheader("Semgrep")
        st.text(analysis_data.get("semgrep", "No Semgrep output."))

    with tab3:
        st.subheader("Dependency Report")
        st.json(dependencies)

        if dep_decision:
            st.subheader("Dependency Policy Decision")
            st.json(dep_decision)

        missing_modules = analysis_data.get("missing_modules", [])
        install_command = analysis_data.get("install_command", "")

        if missing_modules:
            st.error(f"Missing modules detected: {', '.join(missing_modules)}")
            if install_command:
                st.code(install_command, language="bash")
        elif pipeline_status == "success":
            st.success("No missing third-party dependencies detected.")
        else:
            st.info("No missing third-party dependencies detected.")

    with tab4:
        st.subheader("Sandbox Execution Result")
        exec_status = execution_data.get("status", "N/A")
        exec_rc = execution_data.get("returncode", "N/A")
        st.write(f"Status: **{exec_status}** | Exit code: **{exec_rc}**")

        exec_output = execution_data.get("output")
        if exec_output:
            st.subheader("Stdout")
            st.code(sanitize_ui_text(exec_output), language="text")

        exec_errors = execution_data.get("errors")
        if exec_errors:
            headline_err, detail_err = summarize_error_for_display(exec_errors)
            st.subheader("Error Summary")
            st.error(headline_err)
            if detail_err and detail_err != headline_err:
                with st.expander("Technical Error Details", expanded=False):
                    st.code(detail_err, language="text")

        if execution_data.get("details"):
            with st.expander("Execution Details", expanded=False):
                st.json(_sanitize_payload(execution_data.get("details", {})))

    with tab5:
        st.subheader("Pytest Output")
        st.text(sanitize_ui_text(pytest_data.get("output", "No pytest output.")))

        if pytest_data.get("errors"):
            pytest_headline, pytest_detail = summarize_error_for_display(pytest_data.get("errors", ""))
            st.subheader("Pytest Error Summary")
            st.error(pytest_headline)
            if pytest_detail and pytest_detail != pytest_headline:
                with st.expander("Technical Pytest Error Details", expanded=False):
                    st.code(pytest_detail, language="text")

        with st.expander("Pytest Details", expanded=False):
            st.json(_sanitize_payload(pytest_data.get("details", {})))

    with tab6:
        gen_err_msg = sanitize_ui_text((llm_data.get("generation", {}) or {}).get("error", "") or "")
        debug_err_msg = sanitize_ui_text((llm_data.get("debug", {}) or {}).get("error", "") or "")
        if gen_err_msg or debug_err_msg:
            st.subheader("AI / LLM Service Status")
            if gen_err_msg:
                st.warning(f"Code generation error (not a runtime crash): {summarize_error_for_display(gen_err_msg)[0]}")
            if debug_err_msg:
                st.warning(f"Bug debugging error (not a runtime crash): {summarize_error_for_display(debug_err_msg)[0]}")

        if bug_explanation:
            st.subheader("Root-Cause Explanation")
            st.markdown(sanitize_ui_text(bug_explanation))
        else:
            st.info("No bug explanation available for this run.")

        if fix_verification:
            st.subheader("Suggested vs. Verified Fix Status")
            st.write(describe_fix_verification(fix_verification))
            st.json(_sanitize_payload(fix_verification))
            suggested_code = fix_verification.get("suggested_code", "")
            if suggested_code and not fix_verification.get("verified", False):
                st.warning("Candidate fix was NOT verified by sandbox execution and tests:")
                st.code(suggested_code, language="python")

    with st.expander("Raw Unified Report JSON", expanded=False):
        st.json(_sanitize_payload(report))