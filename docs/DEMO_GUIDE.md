# Interview Demonstration Guide (5–7 Minutes) — SecureCode AI

Use this script for a structured, honest walkthrough of SecureCode AI. Ensure Docker Desktop is running (`securecode-sandbox:latest` built), `GROQ_API_KEY` is configured in `.env`, and Tesseract is installed before starting:

```powershell
streamlit run app.py
```

---

## Timeline Overview

| Minute | Step | Mode / Input |
| :--- | :--- | :--- |
| 0:00–1:00 | Problem, Motivation & Architecture | Slides / `docs/ARCHITECTURE.md` |
| 1:00–2:15 | Valid Python Function (`success`) | Paste Code |
| 2:15–3:30 | Security Vulnerability Detection (`eval`) | Paste Code |
| 3:30–5:00 | Runtime Bug, Debugger Suggestion & Honest Pytest Verification | Paste Code |
| 5:00–6:00 | Multimodal OCR + Dependency Policy Guard (`strict`) | Image Upload / Paste Code |
| 6:00–7:00 | Docker Isolation Boundaries, Trade-offs & Future Work | `docs/SECURITY.md` |

---

## Step 1 — Problem & Architecture (0:00–1:00)

- **Explain:** AI coding tools frequently execute unreviewed generated code directly on the host or mark a fix "verified" before running real tests. SecureCode AI routes **Text Prompts**, **Pasted Code**, and **Code Screenshots** through AST dependency checking, static analysis (Bandit/Pylint/Semgrep), an offline non-root Docker sandbox, an AI debugger, and sandboxed pytest verification.
- **Highlight briefly:** Point to the pipeline sidebar and `docs/ARCHITECTURE.md` Mermaid diagram.

---

## Step 2 — Valid Python Execution & Verification (1:00–2:15)

- **Action:** Select **Paste Code**, policy **fallback**, and submit:

```python
def factorial(n: int) -> int:
    if n < 0:
        raise ValueError("n must be non-negative")
    result = 1
    for i in range(2, n + 1):
        result *= i
    return result


print(factorial(5))
```

- **Expected UI Result:**
  - Green banner: *"Pipeline completed: all security, execution, and test checks passed."*
  - Overview: `Code Executed in Sandbox: Yes`, `Fix Verification: No runtime fix needed`.
  - **Dynamic Execution** tab shows `Exit code: 0` and stdout `120`.
  - **Pytest Results** tab shows generated test counts (`passed > 0`, `failed = 0`).
- **Explain:** Static checks ran first, execution ran inside `--network=none` Docker container, and generated tests verified normal, boundary, and error paths.
- **Do NOT claim:** Do not claim generated tests prove total correctness for arbitrary untested inputs.

---

## Step 3 — Static Vulnerability Detection: `eval` (2:15–3:30)

- **Action:** Paste vulnerable code into **Paste Code**:

```python
def run_calc(user_expr: str):
    return eval(user_expr)


print(run_calc("2 + 3"))
```

- **Expected UI Result:**
  - Static analysis metrics report Bandit issue(s) (`B307` / use of `eval`) and Pylint/Semgrep findings where rules apply.
  - Even if `run_calc("2 + 3")` executes cleanly in the sandbox, Overview shows a distinct static-analysis warning explaining that **static security findings are separate from runtime execution results**.
  - **Static Analysis** tab shows full Bandit, Pylint, and Semgrep outputs.
- **Explain:** Static analysis flags unsafe patterns (`eval`) even when a happy-path input doesn't crash; security/style auto-fixes re-run static analysis afterward instead of assuming the fix is clean.
- **Do NOT claim:** Do not claim static analyzers catch every zero-day or business-logic vulnerability.

---

## Step 4 — Runtime Bug, Ambiguous Fix vs. Verified Fix (3:30–5:00)

- **Action:** Submit buggy code in **Paste Code**:

```python
def average(nums):
    return sum(nums) / len(nums)


print(average([]))
```

- **Expected UI Result:**
  - Initial sandbox execution catches `ZeroDivisionError: division by zero` (displayed concisely without dumping raw multi-line tracebacks by default).
  - **Debugger & Verification** tab shows plain-English explanation + suggested fix and its explicit verification status:
    - If the debugger injects an unconfirmed default like `if not nums: return 0.0` without an explicit user contract, UI labels it **UNVERIFIED** (`ambiguous` / `executed_ambiguous_unverified` or `executed_failed_tests`), never shows green success, and preserves the original code (`final_code`).
    - If the debugger adds explicit validation (`raise ValueError(...)`) that matches tests and passes both sandbox re-execution and pytest, status becomes **Verified: passed both sandbox execution and pytest suite**.
- **Explain:** Compiling or surviving a single script run does NOT equal verified correctness—tests must pass and ambiguous semantic changes are surfaced honestly instead of silently altering behavior.
- **Do NOT claim:** Do not claim the AI debugger always guesses the user's intended edge-case specification on the first try.

---

## Step 5 — Multimodal OCR & Dependency Policy Check (5:00–6:00)

- **Action (Optional OCR demo):** Switch to **Image Upload** (note that switching modes clears stale results from earlier runs) and upload a PNG screenshot of a small indented Python function.
  - Show that positional reconstruction preserves 4-space indentation from `image_to_data()` bounding boxes, while degraded/low-confidence images emit explicit formatting warnings rather than guessing indentation.
- **Action (Dependency guard demo):** Switch to **Paste Code**, set Dependency Policy to **strict**, and paste `import requests\nprint(requests.__name__)`.
  - **Expected UI Result:** Orange warning banner: *"Code was NOT executed: missing third-party dependencies are not ready under policy."* Overview shows `Code Executed in Sandbox: No`.

---

## Step 6 — Isolation, Trade-offs & Closing (6:00–7:00)

- **Explain Docker isolation (`docs/SECURITY.md`):** Fail-closed (`--pull=never`, no host fallback), `--network=none`, `--read-only`, `--cap-drop=ALL`, non-root `65534:65534`, `noexec` `tmpfs`, symlink-safe `/input` staging (`O_NOFOLLOW`), bounded memory/PIDs/output (`65,536` bytes).
- **Explain trade-offs & future work:**
  - Single-user local workstation scope (relies on local Docker Desktop / kernel isolation; not multi-tenant SaaS).
  - Pre-baked stdlib + pytest container prevents network/supply-chain abuse during execution, at the trade-off of blocking missing PyPI packages unless rewritten under `fallback` policy.
  - Future improvements: browser E2E suite, configurable curated container profiles, multi-file project support, and user-editable contract fields directly in the Streamlit UI.
