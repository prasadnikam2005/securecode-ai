# SecureCode AI — Architecture

## 1. System Workflow

SecureCode AI follows a modular pipeline integrating AI-powered code generation, input processing, dependency analysis, static analysis, Docker-based execution, debugging and automated verification.

```mermaid
flowchart TD
    UI["Streamlit UI (app.py)"] --> Router["Input Router (utils/input_router.py)"]
    Router -->|Text Prompt| Synth["Code Synthesis (modules/code_synthesis.py)"]
    Router -->|Image Upload| OCR["OCR & Indentation Reconstruction (utils/image_processor.py)"]
    Router -->|Paste Code| Orch["Pipeline Orchestrator (modules/pipeline.py)"]
    Synth --> LLM["Groq LLM Core (modules/llm_core.py)"]
    LLM --> Synth
    Synth --> Orch
    OCR --> Orch

    Orch --> Dep["1. Dependency Analysis (utils/dependency_manager.py)"]
    Orch --> SA["2. Static Analysis (modules/static_analysis.py: Bandit, Pylint, Semgrep)"]
    SA -->|Security/Style Issues Found| AutoFix["3. Syntax-Validated Auto-Fix + Static Re-Analysis"]
    AutoFix --> SA

    Orch --> Policy["4. Dependency Policy Gate (utils/dependency_policy.py: strict / fallback / install)"]
    Policy -->|Not Ready or Blocked| Report["Report Builder (utils/report_builder.py)"]
    Policy -->|Dependencies Ready| Dyn["5. Dynamic Execution (modules/dynamic_analysis.py)"]
    Dyn --> Sandbox["Docker Sandbox (utils/sandbox.py)"]

    Dyn -->|Runtime Error| Debug["6. Debugger (modules/debugger.py)"]
    Debug --> LLM
    Debug -->|Valid Candidate Fix + Policy Ready| ReExec["Re-Execute in Docker Sandbox"]
    ReExec --> Sandbox

    Orch --> TestGen["7. Pytest Generator & Runner (modules/test_generator.py)"]
    TestGen --> LLM
    TestGen -->|Run inside Sandbox| Sandbox
    TestGen -->|Promote Fix ONLY if Pytest Passes & Not Ambiguous| Orch

    Orch --> Report
    Report --> UI
```

## 2. Module Responsibilities

| Component | Source Path | Responsibility |
|---|---|---|
| Streamlit UI | `app.py` | Handles user input, application state, execution status, verification results and reports. |
| Input Router | `utils/input_router.py` | Classifies text prompts, pasted code and image uploads into normalized input types. |
| OCR Processor | `utils/image_processor.py` | Performs image validation, preprocessing, Tesseract extraction, confidence calculation and indentation reconstruction. |
| LLM Core | `modules/llm_core.py` | Handles Groq API communication, credential validation, retries, timeouts and sanitized errors. |
| Code Synthesis | `modules/code_synthesis.py` | Generates Python code, extracts LLM responses and validates candidate source using AST parsing. |
| Dependency Manager | `utils/dependency_manager.py` | Identifies Python imports using AST and maps third-party imports to package names. |
| Dependency Policy | `utils/dependency_policy.py` | Enforces `strict`, `fallback` and `install` policies without automatic `pip install`. |
| Static Analysis | `modules/static_analysis.py` | Executes Bandit, Pylint and optional local Semgrep analysis. |
| Docker Sandbox | `utils/sandbox.py` | Manages secure input staging, Docker restrictions, execution limits and container cleanup. |
| Dynamic Analysis | `modules/dynamic_analysis.py` | Coordinates sandboxed code execution and captures runtime results. |
| Debugger | `modules/debugger.py` | Analyzes tracebacks, suggests candidate fixes and detects ambiguous boundary behaviour. |
| Test Generator | `modules/test_generator.py` | Generates, validates and executes pytest test cases inside Docker. |
| Pipeline | `modules/pipeline.py` | Orchestrates processing stages and manages verification states. |
| Report Builder | `utils/report_builder.py` | Generates unified `ReportSchema` and Streamlit-compatible reports. |

## 3. Input Processing and Data Flow

The `route_input()` function prioritizes inputs in the following order:

1. Explicit `code_input`.
2. `image_input`.
3. `text_prompt`.

Supported normalized input types:

- `TEXT_PROMPT`
- `CODE_INPUT`
- `IMAGE_UPLOAD`
- `EMPTY`
- `UNKNOWN`

**Processing paths:**

- **Text Prompt:** Sent to the Groq LLM through code synthesis. Generated Python source is extracted and syntax-validated.
- **Paste Code:** Routed directly to the common `_run_code_pipeline()` processing path.
- **Image Upload:** Processed through `image_to_code_candidate()` using Tesseract OCR and positional indentation reconstruction.

OCR output is passed through `routed.normalized_text`. Confidence information and formatting warnings are propagated through `ReportSchema.notes` to the Streamlit interface.

Invalid Python syntax is rejected through AST validation before dynamic execution.

Dependency policy evaluation checks missing modules before static-analysis auto-fixing. In `fallback` mode, unresolved dependencies after the fallback rewrite result in `dependency_blocked`.

## 4. Dependency and Static Analysis

### Dependency Analysis

The dependency manager uses:

- `ast.parse()` for import extraction.
- `sys.stdlib_module_names` for standard-library identification.
- Import-to-package mapping for common third-party libraries.

Examples:

| Import | Package |
|---|---|
| `PIL` | Pillow |
| `cv2` | opencv-python |
| `yaml` | PyYAML |
| `sklearn` | scikit-learn |
| `bs4` | beautifulsoup4 |

### Static Analysis

| Tool | Purpose |
|---|---|
| Bandit | Python security vulnerability detection. |
| Pylint | Code quality and programming issue analysis. |
| Semgrep | Optional local rule-based static analysis. |

Static-analysis results use structured statuses: `success`, `partial`, `error` and `skipped`.

Candidate auto-fixes undergo syntax validation and static re-analysis before being considered further.

## 5. Docker Sandbox

Submitted Python code and generated pytest suites are executed inside ephemeral Docker containers.

### Security Controls

| Control | Implementation |
|---|---|
| Non-root execution | UID/GID `65534:65534` |
| Network isolation | `--network=none` |
| Read-only root filesystem | `--read-only` |
| Capability restriction | `--cap-drop=ALL` |
| Privilege escalation protection | `no-new-privileges` |
| Input protection | Read-only `/input` mount |
| Temporary storage | Ephemeral `/workspace` and `/tmp` tmpfs |
| Input staging | `O_NOFOLLOW` and `fstat()` |
| Output restriction | 65,536-byte capture limit |
| Execution control | Resource limits and timeouts |
| Cleanup | Container termination and removal |

Docker preflight uses `--pull=never` and blocks execution if the Docker daemon or required `securecode-sandbox:latest` image is unavailable.

**Fail-closed behaviour:** The application never falls back to executing submitted code through host subprocesses. When Docker is unavailable, execution is blocked and sandbox-dependent pytest execution is skipped.

## 6. Debugging and Fix Verification

The debugger parses runtime tracebacks, generates explanations and proposes syntax-validated candidate fixes.

It uses `assess_fix_contract()` and `has_explicit_boundary_contract()` to identify unresolved behavioural ambiguity.

### Verification Lifecycle

| Status | Meaning |
|---|---|
| `suggested_unverified` | Candidate passed syntax validation but has not been verified through execution and testing. |
| `suggested_failed_execution` | Candidate failed sandbox re-execution. |
| `executed_pending_tests` | Candidate executed successfully and awaits pytest verification. |
| `executed_ambiguous_unverified` | Tests passed, but unresolved behavioural ambiguity prevents verification. |
| `executed_failed_tests` | Candidate failed generated pytest checks. |
| `verified_by_execution` | Candidate passed sandbox execution and pytest checks without unresolved ambiguity. |

A candidate is marked `verified=True` only when:

1. Syntax validation succeeds.
2. Docker sandbox re-execution succeeds.
3. Generated pytest execution succeeds.
4. `pytest_result["status"] == "success"`.
5. No unresolved ambiguity remains.

If a candidate fails execution, testing or ambiguity assessment, the original code is preserved as required by the verification workflow.

## 7. Automated Test Generation

The test generator uses the LLM Core to generate:

- Normal test cases.
- Boundary-condition test cases.
- Error-oriented test cases.

Optional `expected_behavior` and `fix_rationale` provide additional context.

Generated test syntax is validated using `ast.parse()` before pytest execution inside the Docker sandbox.

Test outcomes include passed, failed, skipped and errored tests. Passing generated tests provides verification evidence for the tested cases, not formal proof of program correctness.

## 8. Reporting and UI Integration

The pipeline and report builder generate unified `ReportSchema` and Streamlit-compatible report dictionaries.

The interface presents:

- Execution and pipeline statuses.
- Static analysis findings.
- Dependency information.
- Debugging explanations.
- Fix verification results.
- OCR warnings.
- Six detail tabs.
- Raw JSON reports.

The UI tracks `active_mode` to clear stale state when users switch input modes.

Processing failures, execution failures and verification failures are reported separately.

## 9. Failure Handling

| Condition | Pipeline Status | Behaviour |
|---|---|---|
| Missing or invalid Groq API key / API failure during text generation | `error` | Stops before code generation and reports a sanitized error. |
| Groq failure during runtime debugging | `execution_failed` | Preserves the original execution error; no fabricated fix is applied. |
| Unresolved dependencies | `dependency_blocked` | Blocks execution and provides manual installation guidance. |
| Docker unavailable or sandbox image missing | `sandbox_unavailable` | Blocks execution and skips sandboxed pytest. |
| Execution exceeds timeout | `timeout` | Terminates and removes the container. |
| Generated pytest fails or encounters collection errors | `test_failed` | Rejects the candidate fix and preserves the original code. |

## 10. Security Considerations

The architecture combines application-level validation, static analysis and Docker isolation to reduce execution risks.

Key considerations:

- Untrusted source code is not executed directly on the host.
- LLM credentials are validated without exposing secrets.
- External API errors are sanitized.
- Docker execution uses restricted privileges and filesystem access.
- Candidate fixes require execution and test verification.
- Ambiguous corrections are not promoted to verified status.

Docker isolation reduces execution risk but does not eliminate all security threats. The project is intended for local engineering demonstration and learning, not as a hardened production multi-tenant code-execution service.

## 11. Related Documentation

- [Project Overview](../README.md)
- [Security Documentation](SECURITY.md)
- [Demo Guide](DEMO_GUIDE.md)

**Live Application:** https://securecode-ai-3mrnr5hapmjstxniau6u5a.streamlit.app/

**GitHub Repository:** https://github.com/prasadnikam2005/securecode-ai

---

*SecureCode AI — AI-assisted Python code generation, security analysis and test-based verification.*
