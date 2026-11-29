from __future__ import annotations

import inspect
from typing import Any, Dict, List, Optional, Tuple

from modules.code_synthesis import fix_code_with_metadata, generate_code_with_metadata
from modules.debugger import explain_bug_details, has_explicit_boundary_contract, suggest_fix
from modules.dynamic_analysis import run_code_safely
from modules.static_analysis import run_full_analysis
from modules.test_generator import generate_tests, run_tests
from utils.dependency_manager import dependency_summary
from utils.dependency_policy import DependencyDecision, DependencyMode, decide_dependency_action
from utils.input_router import InputType, RoutedInput, route_input
from utils.report_builder import ReportSchema, build_report, format_report_for_streamlit


DEFAULT_EXECUTION_TIMEOUT = 10
DEFAULT_PYTEST_TIMEOUT = 30
DEFAULT_DEPENDENCY_MODE = DependencyMode.FALLBACK


def _llm_block(
    ok: bool = True,
    content: str = "",
    error: str = "",
    latency_ms: int = 0,
    model: str = "",
) -> Dict[str, Any]:
    return {
        "ok": ok,
        "content": content,
        "error": error,
        "latency_ms": latency_ms,
        "model": model,
    }


def _safe_notes(notes: Optional[List[str]] = None) -> List[str]:
    if not notes:
        return []
    return [str(note) for note in notes if str(note).strip()]


def _build_dependency_notes(dep_report: Dict[str, Any]) -> List[str]:
    notes: List[str] = []

    missing = dep_report.get("missing_modules", []) or []
    install_command = dep_report.get("install_command", "")

    if missing:
        notes.append(f"Missing dependencies detected: {', '.join(missing)}")
        if install_command:
            notes.append(f"Suggested install command: {install_command}")
    else:
        notes.extend(dep_report.get("notes", []) or [])

    return notes


def _build_bandit_feedback(bandit_result: Dict[str, Any]) -> str:
    issues = bandit_result.get("issues", []) or []
    if not issues:
        return ""

    lines = []
    for item in issues:
        test_id = item.get("test_id", "UNKNOWN")
        issue_text = item.get("issue_text", "")
        severity = item.get("severity", "")
        lines.append(f"- {test_id} [{severity}]: {issue_text}")

    return (
        "You are fixing security vulnerabilities in Python code.\n\n"
        "Bandit detected the following issues:\n"
        + "\n".join(lines)
        + "\n\n"
        "STRICT RULES:\n"
        "- NEVER use hardcoded passwords, secrets, or credentials\n"
        "- Replace hardcoded values with secure input (e.g., input() or getpass.getpass())\n"
        "- Ensure the fix actually removes the vulnerability\n"
        "- Do NOT reintroduce the same issue\n"
        "- Return ONLY corrected Python code\n\n"
        "Fix the code now."
    )


def _is_sandbox_unavailable(result: Optional[Dict[str, Any]]) -> bool:
    if not isinstance(result, dict):
        return False
    if result.get("status") != "error":
        return False
    err_text = str(result.get("errors") or result.get("output") or "").lower()
    return any(
        marker in err_text
        for marker in (
            "docker",
            "sandbox image",
            "sandbox is unavailable",
            "container",
            "pull=never",
        )
    )


def _skipped_pytest_payload(reason: str) -> Dict[str, Any]:
    return {
        "status": "skipped",
        "output": None,
        "errors": reason,
        "summary": {
            "passed": 0,
            "failed": 0,
            "skipped": 0,
            "errors": 0,
            "generated_tests": 0,
        },
    }


def _attempt_dependency_rewrite(
    *,
    working_code: str,
    dep_report: Dict[str, Any],
    dependency_mode: DependencyMode,
    allow_install: bool,
    notes: List[str],
) -> Tuple[str, Dict[str, Any], DependencyDecision, bool]:
    """
    Under FALLBACK mode when dependencies are missing, try one stdlib-only rewrite and
    re-evaluate dependencies and static analysis. Never installs packages.
    """
    missing = dep_report.get("missing_modules", []) or []
    rewrite_feedback = (
        "Rewrite this Python code to use ONLY the Python standard library so it has zero "
        f"external third-party dependencies (replace missing modules: {', '.join(missing)})."
    )
    fix_meta = fix_code_with_metadata(working_code, rewrite_feedback)
    if not fix_meta.ok or not fix_meta.validated_code.strip():
        notes.append(f"Dependency fallback rewrite failed: {fix_meta.error or 'invalid code'}")
        decision = decide_dependency_action(missing, mode=dependency_mode, allow_install=allow_install)
        return working_code, dep_report, decision, False

    rewritten_code = fix_meta.validated_code
    new_dep_report = dependency_summary(rewritten_code)
    new_decision = decide_dependency_action(
        new_dep_report.get("missing_modules", []) or [],
        mode=dependency_mode,
        allow_install=allow_install,
    )
    if new_decision.dependencies_ready:
        notes.append("Fallback rewrite removed missing external dependencies.")
        return rewritten_code, new_dep_report, new_decision, True

    notes.append("Fallback rewrite did not resolve all missing dependencies.")
    orig_decision = decide_dependency_action(missing, mode=dependency_mode, allow_install=allow_install)
    return working_code, dep_report, orig_decision, False


def _determine_pipeline_status(
    *,
    analysis: Dict[str, Any],
    dep_decision: DependencyDecision,
    initial_execution: Dict[str, Any],
    final_execution: Dict[str, Any],
    fix_verification: Dict[str, Any],
    pytest_result: Dict[str, Any],
) -> str:
    analysis_status = str(analysis.get("summary", {}).get("analysis_status", "unknown")).lower()

    if not dep_decision.dependencies_ready:
        return "dependency_blocked"

    if _is_sandbox_unavailable(final_execution) or _is_sandbox_unavailable(pytest_result):
        return "sandbox_unavailable"

    if final_execution.get("status") == "timeout" or pytest_result.get("status") == "timeout":
        return "timeout"

    if analysis_status == "error":
        return "static_analysis_failed"

    exec_ok = (
        final_execution.get("status") == "success"
        and final_execution.get("returncode", 0) == 0
    )
    if not exec_ok:
        return "execution_failed"

    pytest_status = str(pytest_result.get("status") or "").lower()
    if pytest_status in {"failed", "error"}:
        return "test_failed"

    had_initial_failure = (
        initial_execution.get("status") in {"failed", "error", "timeout"}
        or initial_execution.get("returncode", 0) != 0
    )
    if had_initial_failure and not fix_verification.get("verified", False):
        if fix_verification.get("status") == "executed_ambiguous_unverified":
            return "partial_success"
        return "execution_failed"

    if analysis_status == "partial" or pytest_status == "skipped":
        return "partial_success"

    return "success"


def _call_suggest_fix(code: str, error_text: str, expected_behavior: str) -> Dict[str, Any]:
    sig = inspect.signature(suggest_fix)
    has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
    if "expected_behavior" in sig.parameters or has_varkw:
        return suggest_fix(code, error_text, expected_behavior=expected_behavior)
    return suggest_fix(code, error_text)


def _call_generate_tests(
    code: str,
    *,
    expected_behavior: str,
    fix_rationale: str,
) -> str:
    sig = inspect.signature(generate_tests)
    has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
    kwargs: Dict[str, Any] = {}
    if ("expected_behavior" in sig.parameters or has_varkw) and expected_behavior:
        kwargs["expected_behavior"] = expected_behavior
    if ("fix_rationale" in sig.parameters or has_varkw) and fix_rationale:
        kwargs["fix_rationale"] = fix_rationale
    return generate_tests(code, **kwargs)


def _run_code_pipeline(
    *,
    input_mode: str,
    original_input: str,
    code: str,
    notes: Optional[List[str]] = None,
    llm_generation_block: Optional[Dict[str, Any]] = None,
    dependency_mode: DependencyMode = DEFAULT_DEPENDENCY_MODE,
    allow_install: bool = False,
    expected_behavior: str = "",
) -> ReportSchema:
    """
    Shared pipeline for code-like inputs:
    1. Dependency analysis & single-pass static analysis
    2. Security / style auto-fix with static re-analysis
    3. Dependency policy enforcement (fail closed when dependencies are not ready)
    4. Fail-closed Docker sandbox execution
    5. Debugger explanation + validated, execution-verified fix loop
    6. Single-pass test generation + Docker sandbox pytest execution
    7. Honest overall status classification and unified report construction
    """
    notes = _safe_notes(notes)

    original_generated_code = code
    working_code = code.rstrip("\r\n") + "\n"
    auto_fixed_code = ""
    auto_fix_applied = False
    llm_gen = llm_generation_block or _llm_block(ok=True, content=original_generated_code)

    dep_report = dependency_summary(working_code)
    analysis = run_full_analysis(working_code, dep_report=dep_report)
    notes.extend(_build_dependency_notes(dep_report))

    # Halt cleanly on syntax-invalid submitted code instead of letting style auto-fix
    # silently rewrite broken syntax and report overall success.
    if dep_report.get("syntax_error"):
        syntax_msg = str(dep_report["syntax_error"])
        return build_report(
            input_mode=input_mode,
            original_input=original_input,
            generated_code=original_generated_code,
            fixed_code="",
            final_code=original_generated_code,
            bug_explanation="",
            generated_tests="",
            llm_generation=llm_gen,
            llm_debug=_llm_block(ok=False, error=syntax_msg),
            analysis=analysis,
            dependency_decision=decide_dependency_action(
                [], mode=dependency_mode, allow_install=allow_install
            ).to_dict(),
            execution={
                "status": "error",
                "output": None,
                "errors": syntax_msg,
                "returncode": -1,
            },
            pytest_result=_skipped_pytest_payload(
                f"Test generation and execution skipped due to syntax error: {syntax_msg}"
            ),
            status="error",
            notes=notes,
        )

    # 1) Check dependency policy BEFORE auto-fix so style/lint rewrites cannot silently
    # strip unused imports and bypass STRICT/INSTALL policies.
    dep_decision = decide_dependency_action(
        dep_report.get("missing_modules", []) or [],
        mode=dependency_mode,
        allow_install=allow_install,
    )
    if not dep_decision.dependencies_ready and dep_decision.should_rewrite:
        working_code, dep_report, dep_decision, rewrote = _attempt_dependency_rewrite(
            working_code=working_code,
            dep_report=dep_report,
            dependency_mode=dependency_mode,
            allow_install=allow_install,
            notes=notes,
        )
        if rewrote:
            auto_fixed_code = working_code
            auto_fix_applied = True
            analysis = run_full_analysis(working_code, dep_report=dep_report)

    notes.append(dep_decision.reason)

    if not dep_decision.dependencies_ready or dep_decision.should_stop:
        if dep_decision.should_install:
            notes.append("Runtime package installation is not executed automatically in sandbox mode.")
        return build_report(
            input_mode=input_mode,
            original_input=original_input,
            generated_code=original_generated_code,
            fixed_code=auto_fixed_code if auto_fix_applied else "",
            final_code=working_code,
            bug_explanation="",
            generated_tests="",
            llm_generation=llm_gen,
            llm_debug=_llm_block(
                ok=False,
                content="",
                error="Execution stopped because required dependencies are not ready.",
            ),
            analysis=analysis,
            dependency_decision=dep_decision.to_dict(),
            execution={
                "status": "skipped",
                "output": None,
                "errors": "Execution skipped because required dependencies are missing.",
                "returncode": -1,
            },
            pytest_result=_skipped_pytest_payload(
                "Execution skipped because required dependencies are missing."
            ),
            status="dependency_blocked",
            notes=notes,
        )

    # 2) Security auto-fix pass (only updates & re-analyzes if syntax-valid & distinct)
    bandit_issues_list = analysis.get("bandit", {}).get("issues", []) or []
    bandit_summary = analysis.get("bandit", {}).get("summary", {}) or {}
    bandit_issues = int(bandit_summary.get("issues_total", 0) or 0)
    semgrep_findings_list = analysis.get("semgrep", {}).get("findings", []) or []
    if semgrep_findings_list:
        sg_rules = [str(f.get("rule_id") or f.get("check_id") or "") for f in semgrep_findings_list if f.get("rule_id") or f.get("check_id")]
        if sg_rules:
            notes.append(f"Initial Semgrep findings: {', '.join(sg_rules)}")
    if bandit_issues > 0:
        b_rules = [str(i.get("test_id") or i.get("rule_id") or "") for i in bandit_issues_list if i.get("test_id") or i.get("rule_id")]
        if b_rules:
            notes.append(f"Initial Bandit findings: {', '.join(b_rules)}")
        try:
            bandit_feedback = _build_bandit_feedback(analysis.get("bandit", {}))
            sec_fix = fix_code_with_metadata(working_code, bandit_feedback)
            if sec_fix.ok and sec_fix.validated_code.strip() and sec_fix.validated_code.strip() != working_code.strip():
                working_code = sec_fix.validated_code
                auto_fixed_code = sec_fix.validated_code
                auto_fix_applied = True
                notes.append(f"Security auto-fix applied based on Bandit issues: {bandit_issues}")
                dep_report = dependency_summary(working_code)
                analysis = run_full_analysis(working_code, dep_report=dep_report)
            elif not sec_fix.ok and sec_fix.error:
                notes.append(f"Security auto-fix rejected: {sec_fix.error}")
        except Exception as exc:
            notes.append(f"Security auto-fix failed: {exc}")

    # 3) Code-quality auto-fix pass (re-analyzes static tools afterward)
    pylint_summary = analysis.get("pylint", {}).get("summary", {}) or {}
    pylint_issues = int(pylint_summary.get("code_message_count", 0) or 0)
    if pylint_issues > 0:
        try:
            pylint_feedback = analysis.get("pylint", {}).get("output", "") or ""
            style_fix = fix_code_with_metadata(working_code, pylint_feedback)
            if style_fix.ok and style_fix.validated_code.strip() and style_fix.validated_code.strip() != working_code.strip():
                working_code = style_fix.validated_code
                auto_fixed_code = style_fix.validated_code
                auto_fix_applied = True
                notes.append(f"Style auto-fix applied based on Pylint issues: {pylint_issues}")
                dep_report = dependency_summary(working_code)
                analysis = run_full_analysis(working_code, dep_report=dep_report)
            elif not style_fix.ok and style_fix.error:
                notes.append(f"Style auto-fix rejected: {style_fix.error}")
        except Exception as exc:
            notes.append(f"Style auto-fix failed: {exc}")

    # Re-verify dependency readiness if security/style auto-fix introduced any new module
    if auto_fix_applied:
        dep_decision = decide_dependency_action(
            dep_report.get("missing_modules", []) or [],
            mode=dependency_mode,
            allow_install=allow_install,
        )
        if not dep_decision.dependencies_ready or dep_decision.should_stop:
            notes.append("Auto-fix introduced unresolved dependencies; blocking execution.")
            return build_report(
                input_mode=input_mode,
                original_input=original_input,
                generated_code=original_generated_code,
                fixed_code=auto_fixed_code,
                final_code=working_code,
                bug_explanation="",
                generated_tests="",
                llm_generation=llm_gen,
                llm_debug=_llm_block(
                    ok=False,
                    content="",
                    error="Execution stopped because required dependencies are not ready.",
                ),
                analysis=analysis,
                dependency_decision=dep_decision.to_dict(),
                execution={
                    "status": "skipped",
                    "output": None,
                    "errors": "Execution skipped because required dependencies are missing.",
                    "returncode": -1,
                },
                pytest_result=_skipped_pytest_payload(
                    "Execution skipped because required dependencies are missing."
                ),
                status="dependency_blocked",
                notes=notes,
            )

    # 4) Dynamic execution in fail-closed Docker sandbox
    initial_execution = run_code_safely(working_code, timeout=DEFAULT_EXECUTION_TIMEOUT)
    final_execution = dict(initial_execution)
    pre_runtime_fix_code = working_code

    bug_explanation = ""
    llm_debug_block = _llm_block(ok=False, content="")
    runtime_fixed_code = ""
    candidate_promoted_for_tests = False
    candidate_fix = ""
    cand_dep_report: Dict[str, Any] = dep_report
    fix_verification: Dict[str, Any] = {
        "attempted": False,
        "suggested": False,
        "executed": False,
        "verified": False,
        "status": "not_needed",
        "contract_status": (
            "explicit_user_contract"
            if has_explicit_boundary_contract(expected_behavior)
            else "existing_code"
        ),
        "rationale": "",
    }

    sandbox_unavailable = _is_sandbox_unavailable(initial_execution)
    execution_failed = (
        initial_execution.get("status") in {"failed", "error", "timeout"}
        or initial_execution.get("returncode", 0) != 0
    )
    execution_error_text = str(
        initial_execution.get("errors") or initial_execution.get("output") or ""
    )

    if sandbox_unavailable:
        notes.append("Docker sandbox is unavailable; skipping debugger fixes and test execution.")
        pytest_result = _skipped_pytest_payload(
            str(initial_execution.get("errors") or "Docker sandbox is unavailable.")
        )
        final_status = _determine_pipeline_status(
            analysis=analysis,
            dep_decision=dep_decision,
            initial_execution=initial_execution,
            final_execution=final_execution,
            fix_verification=fix_verification,
            pytest_result=pytest_result,
        )
        return build_report(
            input_mode=input_mode,
            original_input=original_input,
            generated_code=original_generated_code,
            fixed_code=auto_fixed_code if auto_fix_applied else "",
            final_code=working_code,
            bug_explanation="",
            generated_tests="",
            llm_generation=llm_gen,
            llm_debug=llm_debug_block,
            analysis=analysis,
            dependency_decision=dep_decision.to_dict(),
            execution=final_execution,
            fix_verification=fix_verification,
            pytest_result=pytest_result,
            status=final_status,
            notes=notes,
        )

    # 5) Runtime debugging + validated fix re-execution (when code fails, not infra error)
    if execution_failed and initial_execution.get("status") != "timeout":
        notes.append("Dynamic execution failed; debugger was invoked.")
        fix_verification["attempted"] = True

        try:
            debug_details = explain_bug_details(working_code, execution_error_text)
            bug_explanation = str(debug_details.get("explanation") or "")
            llm_debug_block = _llm_block(
                ok=bool(bug_explanation.strip()),
                content=bug_explanation,
                latency_ms=int(debug_details.get("latency_ms", 0) or 0),
                model=str(debug_details.get("model", "") or ""),
            )
        except Exception as exc:
            bug_explanation = f"Debugger failed: {exc}"
            llm_debug_block = _llm_block(ok=False, error=str(exc))

        try:
            suggested = _call_suggest_fix(working_code, execution_error_text, expected_behavior)
            if suggested.get("ok") and str(suggested.get("code") or "").strip():
                candidate_fix = str(suggested["code"])
                fix_verification["suggested"] = True
                fix_verification["suggested_code"] = candidate_fix
                fix_verification["contract_status"] = str(
                    suggested.get("contract_status") or fix_verification["contract_status"]
                )
                fix_verification["rationale"] = str(suggested.get("rationale") or "")
                fix_verification["ambiguous"] = bool(suggested.get("ambiguous", False))
                fix_verification["status"] = str(suggested.get("status") or "suggested_unverified")

                cand_dep_report = dependency_summary(candidate_fix)
                cand_dep_decision = decide_dependency_action(
                    cand_dep_report.get("missing_modules", []) or [],
                    mode=dependency_mode,
                    allow_install=allow_install,
                )
                if not cand_dep_decision.dependencies_ready:
                    fix_verification["status"] = "rejected_missing_dependencies"
                    fix_verification["reason"] = "Candidate fix introduced unresolved external dependencies."
                    notes.append(
                        "Proposed runtime fix introduces missing dependencies and was not promoted."
                    )
                else:
                    re_execution = run_code_safely(candidate_fix, timeout=DEFAULT_EXECUTION_TIMEOUT)
                    fix_verification["executed"] = True
                    fix_verification["re_execution"] = re_execution
                    if re_execution.get("status") == "success" and re_execution.get("returncode", 0) == 0:
                        final_execution = {
                            **re_execution,
                            "initial_execution": initial_execution,
                        }
                        candidate_promoted_for_tests = True
                        working_code = candidate_fix
                        if fix_verification["ambiguous"]:
                            fix_verification["verified"] = False
                            fix_verification["status"] = "executed_ambiguous_unverified"
                            fix_verification["reason"] = (
                                fix_verification["rationale"]
                                or "Candidate fix executed without crashing, but boundary semantics remain ambiguous."
                            )
                            notes.append(
                                "Proposed runtime fix executed cleanly, but changed boundary behavior without an explicit contract; not marked verified."
                            )
                        else:
                            fix_verification["verified"] = False
                            fix_verification["status"] = "executed_pending_tests"
                            fix_verification["reason"] = (
                                fix_verification["rationale"]
                                or "Candidate fix passed initial sandbox execution; awaiting pytest verification."
                            )
                    else:
                        fix_verification["verified"] = False
                        fix_verification["status"] = "suggested_failed_execution"
                        fix_verification["reason"] = "Candidate fix failed sandbox re-execution; original code preserved."
                        notes.append("Proposed runtime fix did not pass sandbox re-execution.")
            else:
                fix_verification["status"] = str(suggested.get("status") or "rejected_invalid_fix")
                fix_verification["reason"] = str(suggested.get("error") or "Proposed runtime fix was invalid.")
                if suggested.get("error"):
                    notes.append(f"Proposed runtime fix rejected: {suggested['error']}")
        except Exception as exc:
            fix_verification["status"] = "fix_error"
            fix_verification["reason"] = f"Fix proposal/execution error: {exc}"
            notes.append(f"Auto-fix failed: {exc}")

    # 6) Single-pass test generation and pytest execution
    generated_tests = ""
    if str(analysis.get("summary", {}).get("analysis_status", "")).lower() == "error":
        notes.append("Static analysis failed across all analyzers.")

    try:
        generated_tests = _call_generate_tests(
            working_code,
            expected_behavior=expected_behavior,
            fix_rationale=str(fix_verification.get("rationale") or ""),
        )
        pytest_result = run_tests(working_code, generated_tests, timeout=DEFAULT_PYTEST_TIMEOUT)
    except Exception as exc:
        pytest_result = {
            "status": "error",
            "errors": str(exc),
            "output": None,
            "summary": {"passed": 0, "failed": 0, "skipped": 0, "errors": 1, "generated_tests": 0},
        }
        notes.append(f"Test generation/execution failed: {exc}")

    if candidate_promoted_for_tests:
        if pytest_result.get("status") == "success":
            if not fix_verification.get("ambiguous", False):
                runtime_fixed_code = candidate_fix
                fix_verification["verified"] = True
                fix_verification["status"] = "verified_by_execution"
                fix_verification["reason"] = (
                    fix_verification["rationale"]
                    or "Proposed runtime fix passed sandbox re-execution and pytest verification."
                )
                notes.append("Proposed runtime fix passed sandbox re-execution.")
            else:
                runtime_fixed_code = ""
                working_code = pre_runtime_fix_code
                notes.append(
                    "Ambiguous semantic fix passed tests but remains unverified without explicit user confirmation; original code preserved as final_code."
                )
            dep_report = cand_dep_report
            analysis = run_full_analysis(working_code, dep_report=dep_report)
        else:
            runtime_fixed_code = ""
            working_code = pre_runtime_fix_code
            fix_verification["verified"] = False
            fix_verification["status"] = "executed_failed_tests"
            fix_verification["reason"] = (
                "Proposed fix passed sandbox re-execution but violated contract/pytest checks; original code preserved."
            )
            notes.append(fix_verification["reason"])

    # 7) Final status classification (no failed stage can report success)
    final_status = _determine_pipeline_status(
        analysis=analysis,
        dep_decision=dep_decision,
        initial_execution=initial_execution,
        final_execution=final_execution,
        fix_verification=fix_verification,
        pytest_result=pytest_result,
    )

    reported_fixed_code = runtime_fixed_code or (auto_fixed_code if auto_fix_applied else "")

    return build_report(
        input_mode=input_mode,
        original_input=original_input,
        generated_code=original_generated_code,
        fixed_code=reported_fixed_code,
        final_code=working_code,
        bug_explanation=bug_explanation,
        generated_tests=generated_tests,
        llm_generation=llm_gen,
        llm_debug=llm_debug_block,
        analysis=analysis,
        dependency_decision=dep_decision.to_dict(),
        execution=final_execution,
        fix_verification=fix_verification,
        pytest_result=pytest_result,
        status=final_status,
        notes=notes,
    )


def run_pipeline(
    text_prompt: str = "",
    code_input: str = "",
    image_input: Any = None,
    *,
    dependency_mode: DependencyMode = DEFAULT_DEPENDENCY_MODE,
    allow_install: bool = False,
    expected_behavior: str = "",
) -> ReportSchema:
    """
    Main end-to-end pipeline.

    Routes input first, then dispatches to the appropriate processing path.
    """
    routed: RoutedInput = route_input(
        text_prompt=text_prompt,
        code_input=code_input,
        image_input=image_input,
    )

    notes = _safe_notes([routed.notes] if routed.notes else [])

    if routed.input_type == InputType.EMPTY:
        return build_report(
            input_mode=InputType.EMPTY.value,
            original_input="",
            status="empty",
            notes=notes or ["No input provided."],
        )

    if routed.input_type == InputType.CODE_INPUT:
        code = routed.normalized_text.strip()
        if not code:
            return build_report(
                input_mode=InputType.CODE_INPUT.value,
                original_input=routed.raw_text,
                status="error",
                notes=notes or ["Code input was empty after normalization."],
            )
        return _run_code_pipeline(
            input_mode=InputType.CODE_INPUT.value,
            original_input=routed.raw_text,
            code=code,
            notes=notes,
            dependency_mode=dependency_mode,
            allow_install=allow_install,
            expected_behavior=expected_behavior,
        )

    if routed.input_type == InputType.IMAGE_UPLOAD:
        code = routed.normalized_text.strip()
        if not code:
            return build_report(
                input_mode=InputType.IMAGE_UPLOAD.value,
                original_input="",
                status="error",
                notes=notes or ["Image extraction produced no usable text."],
            )
        return _run_code_pipeline(
            input_mode=InputType.IMAGE_UPLOAD.value,
            original_input=code,
            code=code,
            notes=notes,
            dependency_mode=dependency_mode,
            allow_install=allow_install,
            expected_behavior=expected_behavior,
        )

    if routed.input_type == InputType.TEXT_PROMPT:
        prompt = routed.normalized_text.strip()
        if not prompt:
            return build_report(
                input_mode=InputType.TEXT_PROMPT.value,
                original_input=routed.raw_text,
                status="error",
                notes=notes or ["Text prompt was empty after normalization."],
            )

        try:
            gen_meta = generate_code_with_metadata(prompt)
        except Exception as exc:
            return build_report(
                input_mode=InputType.TEXT_PROMPT.value,
                original_input=prompt,
                llm_generation=_llm_block(ok=False, error=str(exc)),
                status="error",
                notes=notes + [f"Code generation failed: {exc}"],
            )

        if not gen_meta.ok or not gen_meta.validated_code.strip():
            return build_report(
                input_mode=InputType.TEXT_PROMPT.value,
                original_input=prompt,
                generated_code=gen_meta.extracted_code,
                llm_generation=_llm_block(
                    ok=False,
                    content=gen_meta.raw_output,
                    error=gen_meta.error or "Code generation failed.",
                    latency_ms=gen_meta.latency_ms,
                    model=gen_meta.model,
                ),
                status="error",
                notes=notes + [gen_meta.error or "Code generation failed."],
            )

        resolved_expected = (
            expected_behavior.strip()
            if (expected_behavior or "").strip()
            else (prompt if has_explicit_boundary_contract(prompt) else "")
        )
        return _run_code_pipeline(
            input_mode=InputType.TEXT_PROMPT.value,
            original_input=prompt,
            code=gen_meta.validated_code,
            notes=notes,
            llm_generation_block=_llm_block(
                ok=True,
                content=gen_meta.validated_code,
                latency_ms=gen_meta.latency_ms,
                model=gen_meta.model,
            ),
            dependency_mode=dependency_mode,
            allow_install=allow_install,
            expected_behavior=resolved_expected,
        )

    return build_report(
        input_mode=InputType.UNKNOWN.value,
        original_input=routed.raw_text,
        status="error",
        notes=notes or ["Input type could not be determined."],
    )


def run_pipeline_as_dict(
    text_prompt: str = "",
    code_input: str = "",
    image_input: Any = None,
    *,
    dependency_mode: DependencyMode = DEFAULT_DEPENDENCY_MODE,
    allow_install: bool = False,
    expected_behavior: str = "",
) -> Dict[str, Any]:
    """
    Convenience wrapper for Streamlit/UI usage.
    """
    report = run_pipeline(
        text_prompt=text_prompt,
        code_input=code_input,
        image_input=image_input,
        dependency_mode=dependency_mode,
        allow_install=allow_install,
        expected_behavior=expected_behavior,
    )
    return format_report_for_streamlit(report)