# SecureCode AI

Multimodal LLM-driven Python code synthesis, dependency-policy enforcement, static analysis, fail-closed Docker sandbox execution, automated debugging, and pytest verification framework.

> **Core engineering principle:** Use LLMs for synthesis and reasoning, and rely on deterministic static analyzers, container isolation, and sandboxed pytest execution as evidence rather than trusting generated code or fixes blindly.

---

## 1. Project Purpose & Intended Users

SecureCode AI demonstrates how LLM-assisted coding workflows can be paired with deterministic verification and local container isolation before code or suggested fixes are presented as trustworthy.

**Intended users:**
- **Developers, students, and technical reviewers/interviewers** evaluating safe local AI code generation, static/dynamic analysis, and bug verification workflows.
- **Scope note:** Designed as a **local single-user workstation application**, not a production multi-tenant SaaS service.

---

## 2. Core Features

1. **Multimodal Input Routing (`utils/input_router.py`):**
   - **Text Prompt:** Distinguishes natural-language coding prompts (including short 1-word prompts such as `quicksort` and prompts containing Python keywords) from raw source code.
   - **Paste Code:** Preserves leading indentation cleanly (including first-line indentation) and treats UI paste intent as code.
   - **Image Upload (`utils/image_processor.py`):** Validates image formats/streams, adapts dark vs. light screenshot luminance, upscales small captures, reads Tesseract OCR data, preserves Python indentation using monospaced word coordinates (`image_to_data`) when confidence/alignment are reliable, and emits explicit warnings when indentation cannot be verified.
2. **Dependency Intelligence & Fail-Closed Policies (`utils/dependency_manager.py`, `utils/dependency_policy.py`):**
   - Inspects imports purely via AST (`ast.parse()`) without executing untrusted code.
   - Uses `sys.stdlib_module_names` and common import-to-PyPI mappings (`PIL` → `Pillow`, `cv2` → `opencv-python`, `yaml` → `PyYAML`, `sklearn` → `scikit-learn`, `bs4` → `beautifulsoup4`).
   - Enforces `strict`, `fallback` (standard-library rewrite), and `install` policies. Never silently runs `pip install`.
3. **Static Analysis & Safe Auto-Fix (`modules/static_analysis.py`, `modules/code_synthesis.py`):**
   - Runs **Bandit**, **Pylint**, and **offline local Semgrep** (when installed) in allowlisted subprocess environments without exposing `GROQ_API_KEY`.
   - Syntax-validates auto-fixes for security/style issues and triggers **static re-analysis** after fixes.
4. **Fail-Closed Docker Sandbox (`utils/sandbox.py`, `modules/dynamic_analysis.py`):**
   - Executes untrusted Python code (`10s` default timeout) and `pytest` suites (`30s` default timeout) strictly inside ephemeral non-root Docker containers (`--network=none`, `--read-only`, `--cap-drop=ALL`, bounded `tmpfs`, bounded output capture). Never falls back to host execution.
5. **Debugger & Verification Contract Semantics (`modules/debugger.py`, `modules/test_generator.py`):**
   - Parses Python tracebacks, generates plain-English explanations, proposes syntax-validated fixes, and distinguishes **suggested**, **executed**, **ambiguous/unconfirmed**, and **pytest-verified** fixes.
   - Generates normal, boundary, and error pytest tests and requires pytest verification before marking any fix `verified`.
6. **Honest Streamlit UI & Unified Reporting (`app.py`, `utils/report_builder.py`):**
   - Displays **Code Executed in Sandbox: Yes/No**, **Static Analysis Findings**, **AI/LLM Service Errors**, **OCR Formatting Warnings**, **Verified vs. Unverified Fixes**, overview metrics (`Static Issues`, `Bandit Issues`, `Semgrep Findings`, `Pylint Score`, `Pytest Passed/Failed/Skipped/Errors`, `Missing Dependencies`, `Static Analysis Status`), six interactive tabs, and an expandable unified JSON report.

---

## 3. Architecture & Execution Flow

High-level flow (detailed sequence and contract transitions in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)):

```
Streamlit UI (app.py)
  → Input Router (utils/input_router.py)
  → Code Synthesis / Groq LLM (modules/code_synthesis.py, modules/llm_core.py) or OCR (utils/image_processor.py)
  → Dependency Analysis & Static Analysis (utils/dependency_manager.py, modules/static_analysis.py)
  → Dependency Policy Gate (utils/dependency_policy.py)
  → Docker Sandbox / Dynamic Analysis (utils/sandbox.py, modules/dynamic_analysis.py)
  → Debugger & Re-Execution (modules/debugger.py)
  → Test Generator & Sandboxed Pytest (modules/test_generator.py)
  → Report Builder (utils/report_builder.py)
  → UI Results (app.py)
```

---

## 4. Technology Stack

- **Frontend / UI:** Streamlit `1.41.1`
- **LLM Client & HTTP:** `groq==0.37.1`, `httpx==0.28.1`, `python-dotenv==1.2.2` (default model `openai/gpt-oss-120b`)
- **OCR & Imaging:** `Pillow==11.1.0`, `pytesseract==0.3.13`, Tesseract OCR binary
- **Static Analysis:** `bandit==1.9.4`, `pylint==4.0.5`, optional local `semgrep==1.162.0`
- **Testing & Sandbox:** `pytest==9.0.3`, Docker Engine (`Dockerfile.sandbox` pinned `python:3.12-slim-bookworm`)

---

## 5. Repository Structure

```text
mywebride-securecode/
├── app.py                        # Streamlit web application and UI status/error presentation
├── Dockerfile.sandbox            # Hardened offline sandbox image definition (Python 3.12 + pytest)
├── pytest.ini                    # Pytest marker configuration (`docker`)
├── requirements.txt              # Pinned core Python dependencies
├── requirements-semgrep.txt      # Optional pinned Semgrep dependency constraints
├── .env.example                  # Environment variable template (placeholder key only)
├── .gitignore                    # Excludes .env, caches, logs, temp files, virtual environments
├── .dockerignore                 # Excludes .env, .git, tests, caches from Docker build context
├── .streamlit/config.toml        # Streamlit local server configuration
├── .github/workflows/ci.yml      # GitHub Actions workflow (py_compile, non-Docker pytest, Bandit)
├── docs/
│   ├── ARCHITECTURE.md           # Pipeline flow, module roles, fix verification state machine
│   ├── SECURITY.md               # Sandbox isolation controls, trust assumptions, known limitations
│   └── DEMO_GUIDE.md             # 5–7 minute technical interview demonstration script
├── modules/
│   ├── code_synthesis.py         # LLM Python generation, markdown extraction, AST checks, auto-fix
│   ├── debugger.py               # Traceback parsing, explanations, fix suggestions, contract checks
│   ├── dynamic_analysis.py       # Docker sandbox execution wrapper
│   ├── llm_core.py               # Key validation, retries, timeouts, secret redaction, delimiters
│   ├── pipeline.py               # End-to-end single-pass pipeline orchestrator
│   ├── static_analysis.py        # Bandit, Pylint, and offline local Semgrep runners
│   └── test_generator.py         # Pytest generation, syntax checks, and sandbox test runner
├── utils/
│   ├── dependency_manager.py     # AST import extraction, stdlib classification, PyPI mappings
│   ├── dependency_policy.py      # strict / fallback / install dependency policy engine
│   ├── image_processor.py        # OCR preprocessing, confidence scoring, indentation reconstruction
│   ├── input_router.py           # Multimodal input classification & normalization
│   ├── report_builder.py         # Unified ReportSchema & Streamlit payload formatter
│   └── sandbox.py                # Fail-closed Docker container lifecycle and security flags
└── tests/                        # Unit, integration, UI AppTest, E2E, and live Docker test suites
```

---

## 6. Installation & Setup on Windows

Prerequisites: Python 3.12 (`python --version`), Git (`git --version`), Docker Desktop (Linux containers), and optionally Tesseract OCR (`tesseract --version`).

Commands below target **Windows PowerShell**:

```powershell
# 1. Clone and enter the repository
git clone https://github.com/prasadnikam2005/securecode-ai.git
cd securecode-ai

# 2. Create and activate a virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 3. Install core pinned dependencies
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

*(Linux/macOS equivalent: `python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt`.)*

---

## 7. Environment & Groq API Configuration

1. Copy `.env.example` to `.env`:

   ```powershell
   Copy-Item .env.example .env
   ```

2. Edit `.env` locally and replace the placeholder with your own Groq API key:

   ```env
   GROQ_API_KEY=your_groq_api_key_here
   GROQ_MODEL=openai/gpt-oss-120b
   GROQ_MAX_TOKENS=2048
   ```

3. **Credential handling:**
   - Never commit `.env` (gitignored) or paste real API keys into code, logs, or screenshots.
   - Missing, empty, whitespace-containing, or placeholder values (e.g., `your_groq_api_key_here`) are rejected before making network calls and sanitized from UI error messages.

---

## 8. Tesseract OCR Setup (Required Only for Image Upload)

1. Install **Tesseract OCR** for Windows (for example via the UB Mannheim Windows installer or `winget install UB-Mannheim.TesseractOCR`).
2. Add the Tesseract installation directory (typically `C:\Program Files\Tesseract-OCR`) to your system/user `PATH`, or configure `pytesseract.pytesseract.tesseract_cmd`.
3. Verify installation:

   ```powershell
   tesseract --version
   ```

If Tesseract is absent or fails, Image Upload returns a clear error banner without crashing or inventing text.

---

## 9. Docker Desktop Setup & Sandbox Image Build

Untrusted user/LLM code and generated pytest suites execute strictly inside Docker Linux containers.

1. Start **Docker Desktop** and ensure **Linux containers** mode is active (`desktop-linux` context).
2. Verify connectivity:

   ```powershell
   docker version
   docker info
   ```

3. Build the sandbox image from the repository root:

   ```powershell
   docker build -f Dockerfile.sandbox -t securecode-sandbox:latest .
   ```

> `Dockerfile.sandbox` pins `python:3.12-slim-bookworm` by immutable multi-arch OCI index digest (`@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64`). Update intentionally when pulling upstream base security patches.

---

## 10. Optional Semgrep Installation (`requirements-semgrep.txt`)

Semgrep is intentionally excluded from core `requirements.txt` because its OpenTelemetry dependency constraints can conflict with unrelated environments. If offline/local Semgrep findings are desired alongside Bandit and Pylint:

```powershell
python -m pip install -r requirements.txt -r requirements-semgrep.txt
```

- Uses local/configured rules (`SECURECODE_SEMGREP_CONFIG`, `.semgrep.yml`, or built-in offline fallback rules), never `semgrep --config=auto`.
- When Semgrep is unavailable, `static_analysis` marks Semgrep as `skipped` and overall static analysis status as `partial` rather than failing silently.
- *Environment note:* Fresh isolated installation from `requirements-semgrep.txt` previously hit a PyPI network/download error in this workstation environment, whereas an existing global Semgrep `1.162.0` binary worked locally.

---

## 11. Running the Streamlit Application & Example Workflows

```powershell
streamlit run app.py
```

Open `http://localhost:8501`. Choose an input mode, select **Dependency Policy** (`fallback` or `strict`), and click **Run SecureCode Pipeline**:

- **Text Prompt example:** `Create a password hashing function using hashlib`
- **Paste Code example:**
  ```python
  def greet(name: str) -> None:
      print("Hello", name)

  greet("SecureCode")
  ```
- **Image Upload tips:** Use high-resolution, single-window monospaced code screenshots (light or dark background) with minimal background clutter, and review extracted code/warnings before relying on results.

See [docs/DEMO_GUIDE.md](docs/DEMO_GUIDE.md) for a guided 5–7 minute demonstration script.

---

## 12. Running Tests & Static Checks

### Non-Docker Unit, Integration, UI & Regression Tests
*(Mocks external Groq/Docker boundaries where appropriate; runs fast locally without live containers or API calls.)*

```powershell
python -m pytest -m "not docker" -q
```

### Live Docker Sandbox Integration Tests
*(Requires running Docker Desktop Linux engine and built `securecode-sandbox:latest` image.)*

```powershell
python -m pytest -m docker -v
```

### Bytecode Compilation & Self-Security Scan

```powershell
python -m py_compile app.py modules/*.py utils/*.py tests/*.py
python -m bandit -q -r app.py modules utils -lll
```

---

## 13. Troubleshooting Common Failures

| Symptom / Banner | Cause | Next Step |
| :--- | :--- | :--- |
| `GROQ_API_KEY is missing` / placeholder error | `.env` missing or placeholder key unchanged | Create `.env` from `.env.example` and set a valid key. |
| `Docker sandbox is unavailable` | Docker Desktop stopped or image missing | Start Docker Desktop (Linux containers) and build `securecode-sandbox:latest`. |
| `Code was NOT executed: missing third-party dependencies...` | `strict` policy or unresolved imports | Switch policy to `fallback` (stdlib rewrite) or inspect suggested packages in Tab 3. |
| `Invalid Python syntax: code was NOT executed` | Submitted/OCR code contains syntax errors | Fix reported line/syntax issue before re-running. |
| `Image OCR extraction failed` / Tesseract error | Missing Tesseract binary or corrupt image | Install Tesseract on `PATH`; upload valid PNG/JPG/WEBP/BMP/TIFF. |
| `OCR formatting warning` | Low OCR confidence or irregular alignment | Inspect and fix extracted indentation manually in pasted code before relying on results. |
| `Generated pytest checks failed...` | Candidate fix or original code failed generated tests | Review Tab 5 (`Pytest Results`) and Tab 6 (`Debugger & Verification`). Unverified fixes are not promoted. |

---

## 14. Verification Evidence vs. Scope Boundaries

- **Verified locally:**
  - Non-Docker unit/integration/UI (`AppTest`) and synthetic real-Tesseract OCR tests (`tests/`).
  - Live Docker sandbox integration tests (`pytest -m docker`: non-root UID `65534`, `--network=none`, `--read-only`, `noexec` tmpfs, timeout kill, cleanup, 64 KiB output cap) against Windows Docker Desktop.
  - Real Groq API connectivity, real Bandit, real Pylint, real global Semgrep `1.162.0`, real Tesseract `5.5.3` OCR, bytecode compilation, and Bandit high-severity scan.
- **Tested with mocks:**
  - Streamlit UI component tests (`tests/test_app_ui.py`, `tests/test_app_smoke.py`) and end-to-end UI error/session-state tests use `streamlit.testing.v1.AppTest` with mocked pipeline payloads rather than a headless Chromium browser suite.
  - Unit tests in `tests/test_llm_core.py`, `tests/test_debugger.py`, `tests/test_test_generator.py`, and `tests/test_pipeline.py` isolate LLM HTTP calls and Docker calls cleanly.
- **Not verified:**
  - Remote execution of `.github/workflows/ci.yml` on GitHub-hosted Ubuntu runners.
  - Clean-room isolated PyPI install of `requirements-semgrep.txt` (blocked by upstream PyPI download error during local check).
  - Multi-user concurrent deployment, HTTPS/auth reverse-proxying, or browser-native DOM E2E automation.
- **Known limitations:**
  - See [docs/SECURITY.md](docs/SECURITY.md) for host/Docker daemon trust boundaries, OCR character-glyph limits (`0` vs `@`, omitted bare `"""`), single-file execution scope, and why generated tests cannot guarantee formal correctness.

---

## 15. Screenshots

Live browser screenshot capture during local verification was interrupted cleanly by user browser control takeover before saving final image assets; no synthetic or unverified screenshots are checked in.

Expected locations once captured locally under `docs/screenshots/`:
- `docs/screenshots/01_paste_code.png` — Paste Code input view and dependency policy selector
- `docs/screenshots/02_success_overview.png` — Successful execution overview, sandbox execution flag, and summary metrics
- `docs/screenshots/03_pytest_results.png` — Pytest Results tab showing generated tests and pass counts
- `docs/screenshots/04_static_analysis_eval.png` — Static Analysis tab showing Bandit/Pylint findings on vulnerable code (`eval`)
- `docs/screenshots/05_debugger_verification.png` — Debugger explanation and unverified vs. verified fix status
- `docs/screenshots/06_ocr_image_upload.png` — Image Upload OCR extraction and formatting notes

---

## 16. Future Improvements

- [ ] Multi-file project and dependency graph analysis
- [ ] Multi-language execution and analyzer profiles beyond Python
- [ ] Configurable, curated container dependency profiles
- [ ] Test quality scoring and mutation/coverage metrics
- [ ] Exportable HTML/PDF reports and persistent local run history
- [ ] Browser-level end-to-end UI test automation

---

## Author & License

- **Author:** Prasad Nikam — Computer Science Engineering (Artificial Intelligence & Machine Learning), GitHub: `https://github.com/prasadnikam2005`
- **License:** Provided as an engineering/portfolio demonstration project; add a formal open-source license file before external redistribution.
