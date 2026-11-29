# 🎬 SecureCode AI — Live Demo & Technical Walkthrough

Explore SecureCode AI through its live Streamlit deployment or run the complete application locally using Docker.

<p align="center">

### 🌐 [Launch SecureCode AI](https://securecode-ai-3mrnr5hapmjstxniau6u5a.streamlit.app/)

**[GitHub Repository](https://github.com/prasadnikam2005/securecode-ai)**

</p>

---

## 📌 1. About This Guide

This guide provides a practical walkthrough of SecureCode AI's capabilities, architecture, execution workflow, and security implementation.

It includes:

- AI-powered Python code generation.
- Multimodal input processing and OCR.
- Dependency analysis and policy enforcement.
- Static security and code-quality analysis.
- Docker-isolated code execution.
- Automated debugging and pytest verification.
- Live deployment and local execution instructions.

**Two ways to explore the project:**

| Environment | What you can explore |
|---|---|
| 🌐 Streamlit Cloud | Live application interface and cloud-supported functionality. |
| 💻 Local Docker | Complete execution, sandboxing, debugging, and pytest workflow. |

---

## 🌐 2. Live Application

**Application:** https://securecode-ai-3mrnr5hapmjstxniau6u5a.streamlit.app/

The application is deployed using Streamlit Community Cloud from the public GitHub repository.

### Available Interface

The application provides three input modes:

1. **Text Prompt** — Describe a Python programming task.
2. **Paste Code** — Submit existing Python code.
3. **Image Upload** — Extract Python code from screenshots using OCR.

The interface also provides a dependency policy selector and pipeline status information.

### Cloud Deployment Limitations

The current Streamlit Community Cloud environment does not provide the Docker daemon required by the project's sandbox implementation.

| Capability | Streamlit Cloud | Local Docker |
|---|---|---|
| Streamlit interface | Available | Available |
| Groq integration | Configured; API calls depend on valid secrets and service availability | Available |
| Input processing | Available | Available |
| Static analysis | Depends on installed tools | Available |
| Docker sandbox execution | Unavailable | Available |
| Sandboxed pytest | Unavailable | Available |
| Complete execution pipeline | Limited | Available |

**Security behaviour:** When Docker is unavailable, the application preserves its fail-closed design. It does not execute submitted code directly on the host.

---

## ⚡ 3. Run the Complete Application Locally

### Prerequisites

- Python 3.12
- Git
- Docker Desktop with Linux containers
- Groq API key
- Tesseract OCR (for image uploads)

### Step 1 — Clone the repository

```bash
git clone https://github.com/prasadnikam2005/securecode-ai.git

cd securecode-ai
```

### Step 2 — Create a virtual environment

**Windows PowerShell:**

```powershell
python -m venv .venv

.\.venv\Scripts\Activate.ps1
```

### Step 3 — Install dependencies

```bash
python -m pip install --upgrade pip

python -m pip install -r requirements.txt
```

### Step 4 — Configure Groq API

Create a local `.env` file:

```powershell
Copy-Item .env.example .env
```

Configure:

```env
GROQ_API_KEY=your_groq_api_key_here
GROQ_MODEL=openai/gpt-oss-120b
GROQ_MAX_TOKENS=2048
```

Never commit real API credentials to GitHub.

### Step 5 — Build the Docker sandbox

Start Docker Desktop and verify connectivity:

```bash
docker version
```

Build the sandbox image:

```bash
docker build -f Dockerfile.sandbox -t securecode-sandbox:latest .
```

### Step 6 — Launch the application

```bash
streamlit run app.py
```

Open http://localhost:8501.

---

## 🎯 4. Practical Demonstration Scenarios

The following examples demonstrate the main engineering capabilities.

### Scenario 1 — Python Code Execution

**Input Mode:** Paste Code

**Dependency Policy:** fallback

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

**Expected output:**

```text
120
```

**What this demonstrates:**

- Python source-code processing.
- Static analysis.
- Docker sandbox execution.
- Generated pytest tests.
- Execution and test reporting.

### Scenario 2 — Security Vulnerability Detection

Submit:

```python
def run_calc(user_expr: str):
    return eval(user_expr)


print(run_calc("2 + 3"))
```

**What to observe:**

- Bandit security findings, including B307 for unsafe `eval()` usage.
- Pylint findings where applicable.
- Optional Semgrep findings when configured rules apply.
- Difference between security findings and runtime execution results.

**Engineering concept:** Code may execute successfully while still containing security vulnerabilities.

### Scenario 3 — Runtime Error & Automated Debugging

Submit:

```python
def average(nums):
    return sum(nums) / len(nums)


print(average([]))
```

**Expected runtime error:**

```text
ZeroDivisionError: division by zero
```

**What to observe:**

- Runtime error detection.
- Traceback explanation.
- Suggested candidate fix.
- Re-execution result.
- Pytest verification status.

**Important:** A suggested fix is not automatically a verified fix. The required sandbox execution and pytest checks must pass before it is marked verified.

### Scenario 4 — Dependency Policy Enforcement

Select the `strict` dependency policy.

Submit:

```python
import requests

print(requests.__name__)
```

If `requests` is unavailable in the configured environment, the application should report that execution is blocked under the strict policy.

**What this demonstrates:**

- AST-based import detection.
- Third-party dependency identification.
- Dependency policy enforcement.
- Fail-closed execution behaviour.

### Scenario 5 — Image-Based Code Extraction

Switch to Image Upload and submit a screenshot containing Python code.

**What to observe:**

- Image preprocessing.
- Tesseract OCR extraction.
- Indentation reconstruction.
- OCR confidence and formatting warnings.

Review extracted code before relying on it.

---

## 🔄 5. Application Processing Pipeline

The application follows this sequence:

```mermaid
flowchart TD
    A["User Input"] --> B["Input Router"]
    B --> C["Code Synthesis / OCR"]
    C --> D["Dependency Analysis"]
    D --> E["Static Analysis"]
    E --> F["Dependency Policy Gate"]
    F --> G["Docker Sandbox"]
    G --> H["Runtime Analysis"]
    H --> I["Debugger"]
    I --> J["Pytest Generator"]
    J --> K["Sandboxed Test Execution"]
    K --> L["Report Builder"]
    L --> M["Streamlit Results"]
```

| Component | Responsibility |
|---|---|
| Input Router | Classifies prompts, code, and images. |
| Code Synthesis / OCR | Generates Python code or extracts it from screenshots. |
| Dependency Manager | Identifies imported modules and dependencies. |
| Static Analysis | Checks security and code quality. |
| Dependency Policy | Controls missing dependency handling. |
| Docker Sandbox | Executes code in an isolated container. |
| Debugger | Explains errors and proposes fixes. |
| Test Generator | Creates and executes pytest tests. |
| Report Builder | Consolidates pipeline results. |

For detailed module responsibilities, see [ARCHITECTURE.md](ARCHITECTURE.md).

---

## 🔐 6. Docker Security Demonstration

The local Docker sandbox applies multiple restrictions to submitted code.

| Security Control | Purpose |
|---|---|
| `--network=none` | Disables container network access. |
| `--read-only` | Restricts writes to the root filesystem. |
| `--cap-drop=ALL` | Drops Linux capabilities. |
| Non-root `65534:65534` | Avoids root execution inside the container. |
| `no-new-privileges` | Prevents privilege escalation through execution. |
| Bounded `tmpfs` | Restricts temporary storage. |
| Execution timeout | Prevents indefinite execution. |
| Output limit | Restricts captured output. |
| Container cleanup | Removes temporary execution environments. |

### Security Considerations

- Docker isolation reduces execution risk but does not eliminate every security threat.
- The host, Docker daemon, dependencies, and external LLM service remain trust boundaries.
- Unavailable Docker execution does not trigger host-execution fallback.
- The project is designed as a local, single-user engineering demonstration, not a production multi-tenant execution service.

See [SECURITY.md](SECURITY.md) for the detailed security model.

---

## 🧪 7. Testing & Verification

The following results were recorded during local project verification.

| Verification | Result |
|---|---|
| Non-Docker tests | 240 passed |
| Docker integration tests | 8 passed |
| Groq API connectivity | Tested |
| Bandit | Real execution tested |
| Pylint | Real execution tested |
| Semgrep | Local execution tested |
| Tesseract OCR | Real OCR execution tested |
| Docker isolation | Tested |
| GitHub Actions PR CI | Passed |

### Run tests

**Non-Docker tests:**

```bash
python -m pytest -m "not docker" -q
```

**Docker integration tests:**

```bash
python -m pytest -m docker -v
```

**Compilation checks:**

```bash
python -m py_compile app.py modules/*.py utils/*.py tests/*.py
```

**Bandit scan:**

```bash
python -m bandit -q -r app.py modules utils -lll
```

### Verification Boundaries

- Streamlit UI tests use AppTest and mocked pipeline payloads rather than browser-native DOM automation.
- Clean-room installation of optional Semgrep dependencies remains unverified.
- Docker integration testing was performed using Windows Docker Desktop with Linux containers.
- Generated tests cannot guarantee formal program correctness.
- Successful cloud deployment verifies application loading, not complete sandbox functionality.

---

## ⚠️ 8. Known Limitations

- Single-file Python execution scope.
- Docker execution unavailable on the current Streamlit Cloud deployment.
- OCR may misinterpret characters and indentation.
- LLM-generated fixes may not match intended business logic.
- Generated tests cannot prove formal correctness.
- Browser-level E2E automation remains incomplete.
- Optional Semgrep clean-room installation remains unverified.

---

## 📚 9. Additional Documentation

| Document | Description |
|---|---|
| [README.md](../README.md) | Project overview, features, setup, and technology stack. |
| [ARCHITECTURE.md](ARCHITECTURE.md) | System architecture and pipeline implementation. |
| [SECURITY.md](SECURITY.md) | Security controls, trust boundaries, and limitations. |
| [DEMO_GUIDE.md](DEMO_GUIDE.md) | Live demonstration and technical walkthrough. |

---

## 👨‍💻 Project Author

**Prasad Nikam**

Computer Science Engineering — Artificial Intelligence & Machine Learning

- GitHub: [@prasadnikam2005](https://github.com/prasadnikam2005)
- Repository: [SecureCode AI](https://github.com/prasadnikam2005/securecode-ai)
- Live Application: [SecureCode AI on Streamlit](https://securecode-ai-3mrnr5hapmjstxniau6u5a.streamlit.app/)

---

<p align="center">

### 🛡️ Generate Code. Analyze Risks. Verify Results.

*An engineering exploration of Generative AI, Python software engineering, static security analysis, Docker isolation, and automated testing.*

</p>
