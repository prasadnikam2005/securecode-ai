# Architecture — SecureCode AI

## 1. Execution Flow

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

---

## 2. Module Responsibilities

| Component | Path | Responsibility |
| :--- | :--- | :--- |
| **Streamlit UI** | `app.py` | Renders sidebar inputs, honest status banners, execution/verification flags, sanitized error summaries, 6 detail tabs, and raw JSON report. Tracks `active_mode` to clear stale state on mode switches. |
| **Input Router** | `utils/input_router.py` | Normalizes inputs into `TEXT_PROMPT`, `CODE_INPUT`, `IMAGE_UPLOAD`, `EMPTY`, or `UNKNOWN`. Handles short prompts (`quicksort`), keyword-rich prompts, and indented pasted code without dropping leading indentation. |
| **OCR Processor** | `utils/image_processor.py` | Validates streams/extensions/formats, normalizes light vs dark luminance, upscales small captures, reads Tesseract `image_to_string` + `image_to_data`, computes real mean word confidence, reconstructs monospaced indentation when positional evidence is reliable, or emits explicit formatting warnings. |
| **LLM Core** | `modules/llm_core.py` | Validates `GROQ_API_KEY` (never leaking secrets), enforces timeouts/retries, sanitizes API/network exceptions, wraps untrusted text in `<untrusted_data>` delimiters, and returns structured `LLMResponse` payloads. |
| **Code Synthesis** | `modules/code_synthesis.py` | Generates Python code via `llm_core`, extracts code from markdown fences safely (including unclosed/multi-fence blocks), enforces AST syntax validation, and provides bounded security/style `fix_code_with_metadata()`. |
| **Dependency Manager & Policy** | `utils/dependency_manager.py`, `utils/dependency_policy.py` | Parses imports via `ast.parse()` (never executing code), checks `sys.stdlib_module_names`, maps common imports (`PIL`, `cv2`, `yaml`, `sklearn`, `bs4`), and enforces `strict`, `fallback` (stdlib rewrite), and `install` policies without automatic host/sandbox `pip install`. |
| **Static Analysis** | `modules/static_analysis.py` | Runs Bandit, Pylint, and offline local Semgrep (when available) with sanitized environments and reports structured per-tool statuses (`success`, `partial`, `error`, `skipped`). |
| **Docker Sandbox & Dynamic Analysis** | `utils/sandbox.py`, `modules/dynamic_analysis.py` | Runs fail-closed Docker preflight (`--pull=never`), stages `/input` (`:ro`) via `O_NOFOLLOW` + `fstat()` into ephemeral `tmpfs` `/workspace` and `/tmp`, runs non-root (`65534:65534`) with `--network=none`, `--read-only`, `--cap-drop=ALL`, resource caps, timeouts, and `65,536`-byte output limits. Never falls back to host subprocesses. |
| **Debugger** | `modules/debugger.py` | Parses Python tracebacks, generates plain-English explanations, proposes syntax-checked candidate fixes, detects unconfirmed boundary defaults (`assess_fix_contract`, `has_explicit_boundary_contract`), and preserves original code when fixes are invalid or ambiguous. |
| **Test Generator** | `modules/test_generator.py` | Generates normal/boundary/error pytest suites honoring optional `expected_behavior` and `fix_rationale`, validates test syntax via `ast.parse`, and executes pytest inside the Docker sandbox. |
| **Pipeline & Report Builder** | `modules/pipeline.py`, `utils/report_builder.py` | Orchestrates the end-to-end single-pass pipeline, enforces verification state transitions, and builds unified `ReportSchema` / Streamlit dictionaries. |

---

## 3. Data Flow & OCR Integration

1. **Input Ingestion:** `route_input()` prioritizes explicit `code_input`, then `image_input`, then `text_prompt`.
2. **OCR Path:** When an image is uploaded, `image_to_code_candidate()` extracts normalized Python code, mean OCR confidence, and formatting/confidence warnings (`notes`). `routed.normalized_text` enters the same `_run_code_pipeline()` path as pasted code, while OCR `notes` flow directly into `ReportSchema.notes` and `app.py` user warnings.
3. **Static Gate Before Execution:** AST syntax checking (`dependency_summary`) runs first. Invalid syntax immediately returns status `"error"` without running auto-fix or Docker execution.
4. **Dependency Policy Before Auto-Fix:** Policy evaluation checks `missing_modules` before Pylint/Bandit auto-fix so unused third-party imports cannot be silently stripped to bypass `strict` or `install` policies. In `fallback` mode, missing imports trigger a rewrite attempt and re-evaluation; if dependencies remain unresolved, execution is blocked (`"dependency_blocked"`).

---

## 4. Fix Verification Semantics

Runtime fixes progress strictly through separate observable states inside `fix_verification`:

1. **Suggested (`suggested_unverified`):** Passed AST syntax validation only; not yet executed.
2. **Executed (`suggested_failed_execution`, `executed_pending_tests`, `executed_ambiguous_unverified`, `executed_failed_tests`):**
   - If sandbox re-execution fails, status stays `"suggested_failed_execution"` and original code is preserved (`verified=False`).
   - If sandbox re-execution succeeds, `executed=True` is set and the candidate is passed to pytest.
   - If `ambiguous=True` (e.g., the debugger invented `return 0.0` on empty input without an explicit boundary contract), the fix is **never** promoted to `verified=True`: original code is restored as `final_code`, resulting in `"executed_ambiguous_unverified"` (`partial_success`) if pytest passes or `"executed_failed_tests"` (`test_failed`) if pytest fails.
3. **Verified (`verified_by_execution`):** Promoted to `verified=True` **only** after passing **both** sandbox re-execution and generated pytest checks (`pytest_result["status"] == "success"`) without unresolved ambiguity.

---

## 5. Graceful Degradation & Failure Modes

| Condition | Pipeline Status | Execution Performed? | Behavior |
| :--- | :--- | :--- | :--- |
| `GROQ_API_KEY` missing / placeholder / API failure in Text Prompt mode | `error` | No | Fails before code generation; sanitizes error and separates AI service failure from execution status. |
| Groq failure during runtime debugging | `execution_failed` | Initial code ran | Initial execution error is preserved; `llm_debug` records the sanitized LLM error; no fabricated fix is applied. |
| Missing dependencies (`strict` / `install` / failed `fallback`) | `dependency_blocked` | No | Never runs automatic `pip install`; prints manual install command cleanly. |
| Docker daemon stopped or `securecode-sandbox:latest` absent | `sandbox_unavailable` | No | Fail-closed preflight blocks execution and skips pytest (`"skipped"`). Never runs code on host. |
| Infinite loop / wall-clock timeout | `timeout` | Stopped on timeout | Container is forcefully terminated (`docker rm -f`); output/error reflects timeout. |
| Generated pytest fails or hits collection error | `test_failed` | Initial / tests ran | Never reports overall `success`; rejects candidate runtime fix back to original code. |
