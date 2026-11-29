from __future__ import annotations

from utils.report_builder import (
    AnalysisSummary,
    LLMBlock,
    ReportSchema,
    build_analysis_summary,
    build_report,
    format_report_for_streamlit,
    report_to_dict,
)


class TestReportBuilder:
    def test_build_analysis_summary_captures_statuses_and_pytest_errors(self) -> None:
        analysis = {
            "bandit": {"status": "success", "output": "B307 found", "summary": {"issues_total": 1}},
            "pylint": {"status": "success", "output": "ok", "summary": {"code_message_count": 2, "score": 7.5}},
            "semgrep": {"status": "skipped", "output": "unavailable", "summary": {}},
            "dependencies": {"missing_modules": ["yaml"], "install_command": "pip install PyYAML"},
            "summary": {"analysis_status": "partial"},
        }
        pytest_res = {
            "status": "error",
            "output": "1 error",
            "errors": "ERROR collecting test_target.py",
            "summary": {"passed": 1, "failed": 0, "skipped": 1, "errors": 1},
        }

        summary = build_analysis_summary(analysis, pytest_res)
        assert isinstance(summary, AnalysisSummary)
        assert summary.bandit_issues == 1
        assert summary.pylint_issues == 2
        assert summary.semgrep_findings == 0
        assert summary.total_static_issues == 3
        assert summary.pylint_score == 7.5
        assert summary.pytest_passed == 1
        assert summary.pytest_skipped == 1
        assert summary.pytest_errors == 1
        assert summary.dependency_missing_count == 1
        assert summary.analysis_status == "partial"

    def test_build_report_and_format_for_streamlit_preserve_and_expose_new_fields(self) -> None:
        report = build_report(
            input_mode="text_prompt",
            original_input="write add function",
            generated_code="def add(a, b):\n    return a - b\n",
            fixed_code="def add(a, b):\n    return a + b\n",
            bug_explanation="Subtracted instead of added.",
            generated_tests="import target\ndef test_add(): assert target.add(1, 2) == 3\n",
            llm_generation={"ok": True, "content": "code", "latency_ms": 42, "model": "groq-test"},
            llm_debug={"ok": True, "content": "debug", "latency_ms": 18, "model": "groq-test"},
            analysis={
                "bandit": {"status": "success", "output": "clean", "summary": {"issues_total": 0}},
                "pylint": {"status": "success", "output": "clean", "summary": {"code_message_count": 0, "score": 10.0}},
                "semgrep": {"status": "success", "output": "clean", "summary": {"findings_total": 0}},
                "dependencies": {"missing_modules": [], "install_command": ""},
                "summary": {"analysis_status": "success"},
            },
            dependency_decision={"mode": "fallback", "should_stop": False, "dependencies_ready": True},
            execution={"status": "success", "output": "No output.", "errors": None, "returncode": 0},
            fix_verification={"attempted": True, "suggested": True, "verified": True, "status": "verified_by_execution"},
            pytest_result={"status": "success", "output": "1 passed", "errors": None, "summary": {"passed": 1}},
            status="success",
            notes=["All checks passed."],
        )

        assert isinstance(report, ReportSchema)
        assert isinstance(report.llm_generation, LLMBlock)
        assert report.final_code == "def add(a, b):\n    return a + b\n"
        assert report_to_dict(report)["fix_verification"]["verified"] is True

        ui = format_report_for_streamlit(report)
        assert ui["meta"]["status"] == "success"
        assert ui["code"]["generated_code"] == "def add(a, b):\n    return a - b\n"
        assert ui["code"]["final_code"] == "def add(a, b):\n    return a + b\n"
        assert ui["llm"]["generation"]["model"] == "groq-test"
        assert ui["llm"]["fix_verification"]["verified"] is True
        assert ui["analysis"]["dependency_decision"]["mode"] == "fallback"
        assert ui["execution"]["returncode"] == 0
        assert ui["pytest"]["output"] == "1 passed"
