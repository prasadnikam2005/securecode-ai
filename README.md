# 🛡️ SecureCode AI

### AI-Powered Python Code Generation, Security Analysis & Sandbox Verification

<p align="center">

**Generate. Analyze. Debug. Test. Verify.**

An AI-assisted Python code engineering platform that combines Large Language Models with static security analysis, Docker isolation, automated debugging, and pytest-based verification.

</p>

---

## 🌟 What is SecureCode AI?

Imagine generating Python code using AI. The code looks correct, but does it actually work? Is it secure? Does it contain bugs? Can it pass meaningful tests?

**SecureCode AI is built to answer these questions.**

It is a multimodal Python code engineering framework that helps users:

- Generate Python code using AI.
- Analyze code for security vulnerabilities and quality issues.
- Identify missing dependencies.
- Execute code inside an isolated Docker sandbox.
- Detect and explain runtime errors.
- Generate automated test cases.
- Verify suggested fixes using pytest.

The central idea is simple:

> 💡 **AI can generate code, but code should earn trust through analysis, isolated execution, and testing.**

### 🎯 Who is this project for?

| Audience | What they can explore |
|---|---|
| 🌱 Beginners & Students | AI code generation, Python debugging, and automated testing. |
| 👨‍💻 Python Developers | Code quality, dependency analysis, security scanning, and debugging. |
| 🔬 AI/ML Engineers | LLM integration, prompt processing, and AI-assisted engineering workflows. |
| 🔐 Security Enthusiasts | Static analysis, Docker isolation, and secure execution concepts. |
| 🏢 Technical Reviewers | Software architecture, verification logic, testing, and engineering decisions. |

<text>**Project scope:** A local, single-user engineering and portfolio demonstration application. It is not a production multi-tenant SaaS service.</text>

---

## ✨ Key Features

### 1. 🤖 AI-Powered Code Generation

- Generate Python code from natural-language instructions.
- Uses the Groq API with the `openai/gpt-oss-120b` model.
- Extracts and validates generated Python code.
- Supports syntax validation and candidate code improvements.

### 2. 🖼️ Multimodal Input Processing

Work with code in three different ways:

| Input Mode | Functionality |
|---|---|
| 💬 Text Prompt | Describe a programming task in natural language. |
| 📝 Paste Code | Submit existing Python code for analysis. |
| 📸 Image Upload | Extract Python code from screenshots using OCR. |

**OCR capabilities:**
- Image validation and preprocessing.
- Light and dark screenshot handling.
- Tesseract-based text extraction.
- Indentation reconstruction using image coordinates.
- Confidence checks and formatting warnings.

### 3. 📦 Intelligent Dependency Analysis

- Detects Python imports using Abstract Syntax Trees (AST).
- Identifies standard-library and third-party dependencies.
- Maps common Python imports to their PyPI package names.
- Supports three dependency policies:

| Policy | Purpose |
|---|---|
| `strict` | Applies strict dependency enforcement. |
| `fallback` | Supports standard-library-based fallback handling. |
| `install` | Enables the configured dependency installation policy. |

No silent dependency installation is performed.

### 4. 🔍 Static Code & Security Analysis

Analyze submitted code using:

- **Bandit** – Python security vulnerability detection.
- **Pylint** – Code quality and potential programming issues.
- **Semgrep** – Optional local static analysis using configured rules.

Additional capabilities:
- Syntax validation of candidate fixes.
- Static re-analysis after auto-fixes.
- Security findings and quality reports.

### 5. 🐳 Isolated Docker Sandbox

Untrusted submitted code and generated pytest suites execute inside ephemeral Docker containers.

Security controls include:

- Non-root execution.
- Disabled container networking.
- Read-only root filesystem.
- Dropped Linux capabilities.
- No-new-privileges execution.
- Bounded temporary storage.
- Restricted execution time.
- Bounded output capture.
- Container cleanup after execution.

<text>**Important:** If Docker sandbox execution is unavailable, the application does not fall back to executing submitted code directly on the host.</text>

### 6. 🐞 Automated Debugging

- Parses Python runtime tracebacks.
- Explains errors in understandable language.
- Identifies potential causes.
- Suggests candidate fixes.
- Supports re-execution and verification.

### 7. 🧪 Automated Pytest Generation

- Generates normal, boundary, and error-oriented test cases.
- Validates generated test syntax.
- Executes tests inside the Docker sandbox.
- Reports passed, failed, skipped, and errored tests.

### 8. 📊 Unified Results & Reporting

The Streamlit interface presents:

- Code execution status.
- Static analysis findings.
- Bandit and Semgrep results.
- Pylint score.
- Missing dependencies.
- Pytest execution results.
- Debugging explanations.
- Verified and unverified fix statuses.
- Unified JSON report.

**Verification principle:** A suggested fix is not automatically a verified fix. The application requires successful pytest verification before labelling a fix as verified.

---

## 🔄 How Does It Work?

The application follows a structured processing pipeline.

```mermaid
flowchart TD
    A["👤 User Input"] --> B["Input Router"]
    B --> C["AI Code Generation / OCR"]
    C --> D["Dependency Analysis"]
    D --> E["Static Security Analysis"]
    E --> F["Dependency Policy Gate"]
    F --> G["Docker Sandbox"]
    G --> H["Runtime Analysis"]
    H --> I["Automated Debugger"]
    I --> J["Pytest Test Generator"]
    J --> K["Sandboxed Test Execution"]
    K --> L["Unified Report"]
    L --> M["📊 Streamlit Dashboard"]
```

### Pipeline Explained

| Step | Component | What happens? |
|---|---|---|
| 01 | Input Router | Identifies whether the input is a prompt, code, or image. |
| 02 | Code Synthesis / OCR | Generates code using an LLM or extracts it from an image. |
| 03 | Dependency Analysis | Identifies imported modules and dependencies. |
| 04 | Static Analysis | Checks security and code quality. |
| 05 | Policy Gate | Applies the selected dependency policy. |
| 06 | Docker Sandbox | Executes code in an isolated environment. |
| 07 | Debugger | Explains runtime errors and suggests fixes. |
| 08 | Test Generator | Creates pytest test cases. |
| 09 | Verification | Executes generated tests inside the sandbox. |
| 10 | Report Builder | Consolidates results for the user interface. |

---

## 🏗️ System Architecture

### Technology Stack

| Category | Technologies |
|---|---|
| 💻 Programming Language | Python 3.12 |
| 🎨 Frontend / UI | Streamlit |
| 🧠 LLM Integration | Groq API, `openai/gpt-oss-120b` |
| 🔎 Code Analysis | Python AST |
| 🔐 Security Analysis | Bandit, Semgrep |
| 📋 Code Quality | Pylint |
| 🐳 Execution Isolation | Docker |
| 🖼️ Image Processing | Pillow, Tesseract OCR, pytesseract |
| 🧪 Testing | Pytest, Streamlit AppTest |
| 🌐 HTTP Communication | HTTPX |
| 🔧 Version Control | Git & GitHub |

### 📁 Project Structure

```text
securecode-ai/
│
├── app.py                       # Main Streamlit application
├── Dockerfile.sandbox           # Docker sandbox image
├── requirements.txt             # Core dependencies
├── requirements-semgrep.txt     # Optional Semgrep dependencies
├── pytest.ini                   # Pytest configuration
├── .env.example                 # Environment variable template
│
├── .github/
│   └── workflows/
│       └── ci.yml               # GitHub Actions CI
│
├── docs/
│   ├── ARCHITECTURE.md          # Detailed system architecture
│   ├── SECURITY.md              # Security model and limitations
│   └── DEMO_GUIDE.md             # Technical demonstration guide
│
├── modules/
│   ├── code_synthesis.py        # AI code generation
│   ├── debugger.py              # Debugging and fix suggestions
│   ├── dynamic_analysis.py      # Docker execution
│   ├── llm_core.py              # LLM communication
│   ├── pipeline.py              # Pipeline orchestration
│   ├── static_analysis.py       # Static security analysis
│   └── test_generator.py        # Pytest generation and execution
│
├── utils/
│   ├── dependency_manager.py    # Import and dependency analysis
│   ├── dependency_policy.py     # Dependency policy enforcement
│   ├── image_processor.py       # OCR and image processing
│   ├── input_router.py          # Input classification
│   ├── report_builder.py        # Unified report generation
│   └── sandbox.py               # Docker sandbox management
│
└── tests/                       # Unit, integration, UI and E2E tests
```

---

## ⚡ Getting Started

Follow these steps to run SecureCode AI locally.

### 📋 Prerequisites

| Requirement | Purpose |
|---|---|
| Python 3.12 | Run the application |
| Git | Clone the repository |
| Docker Desktop | Isolated code execution |
| Groq API Key | AI code generation |
| Tesseract OCR | Image-based code extraction |

Docker is required for sandbox execution. Tesseract is required only for image uploads.

### Step 1️⃣ — Clone the Repository

```bash
git clone https://github.com/prasadnikam2005/securecode-ai.git

cd securecode-ai
```

### Step 2️⃣ — Create a Virtual Environment

**Windows PowerShell:**

```powershell
python -m venv .venv

.\.venv\Scripts\Activate.ps1
```

### Step 3️⃣ — Install Dependencies

```bash
python -m pip install --upgrade pip

python -m pip install -r requirements.txt
```

### Step 4️⃣ — Configure Groq API

Create your local `.env` file:

```powershell
Copy-Item .env.example .env
```

Add your own API key:

```env
GROQ_API_KEY=your_groq_api_key_here
GROQ_MODEL=openai/gpt-oss-120b
GROQ_MAX_TOKENS=2048
```

🔐 **Never upload your real API key to GitHub.** The `.env` file is intended to remain local.

### Step 5️⃣ — Build the Docker Sandbox

Start Docker Desktop and verify the Docker engine:

```bash
docker version
```

Build the sandbox image:

```bash
docker build -f Dockerfile.sandbox -t securecode-sandbox:latest .
```

### Step 6️⃣ — Launch the Application

```bash
streamlit run app.py
```

Open your browser:

**http://localhost:8501**

🎉 SecureCode AI is now running locally.

---

## 🧑‍💻 Try It Yourself

Here are some example tasks to explore the application.

### 💬 Example 1 — Generate Python Code

```text
Create a password hashing function using hashlib.
```

### 📝 Example 2 — Analyze Existing Code

```python
def greet(name: str) -> None:
    print("Hello", name)

greet("SecureCode")
```

### 🔐 Example 3 — Security Analysis

Submit a Python program containing an unsafe `eval()` call and inspect the Bandit and optional Semgrep findings.

### 🐞 Example 4 — Debugging

Submit code containing a runtime error. Review the explanation, suggested fix, execution result, and pytest verification status.

### 📸 Example 5 — Image-Based Code Extraction

Upload a screenshot of Python code and inspect the extracted source, indentation, and OCR warnings.

📖 For a complete walkthrough, see [`docs/DEMO_GUIDE.md`](docs/DEMO_GUIDE.md).

---

## 🧪 Testing & Quality Checks

Testing is an important part of SecureCode AI.

### Run Unit, Integration, and UI Tests

These tests run without requiring live Docker containers or API calls for the mocked external boundaries.

```bash
python -m pytest -m "not docker" -q
```

### Run Docker Integration Tests

Requires Docker Desktop and the built sandbox image.

```bash
python -m pytest -m docker -v
```

### Run Python Compilation Checks

```bash
python -m py_compile app.py modules/*.py utils/*.py tests/*.py
```

### Run Bandit Security Checks

```bash
python -m bandit -q -r app.py modules utils -lll
```

### ✅ Verification Evidence

The following results were obtained during local project verification:

| Verification | Result |
|---|---|
| Non-Docker Test Suite | 240 passed |
| Docker Integration Tests | 8 passed |
| Groq API Connectivity | Successfully tested |
| Bandit | Real tool execution tested |
| Pylint | Real tool execution tested |
| Semgrep | Local installation tested |
| Tesseract OCR | Real OCR execution tested |
| Docker Isolation | Security controls tested |
| GitHub Actions PR CI | Passed |

**Testing boundaries:**

- Streamlit UI tests use `AppTest` and mocked pipeline payloads, not browser-native DOM automation.
- Optional Semgrep clean-room dependency installation remains unverified because of a PyPI download error during local testing.
- Docker integration verification was performed using Windows Docker Desktop with its Linux container engine.
- Generated tests provide useful verification evidence but cannot mathematically guarantee program correctness.

---

## 🔐 Security Model & Limitations

SecureCode AI applies multiple security controls before and during code execution.

### Security Controls

- Non-root container execution.
- Disabled container networking.
- Read-only container root filesystem.
- Dropped Linux capabilities.
- No-new-privileges configuration.
- Bounded temporary storage.
- Execution timeouts.
- Restricted output capture.
- Automatic container cleanup.
- No direct host-execution fallback.

### ⚠️ Important Security Note

Docker isolation reduces execution risk but does not eliminate every possible security threat.

The host operating system, Docker daemon, application dependencies, and external LLM service remain trust boundaries.

This project is intended for local engineering demonstration and learning, not as a hardened production code-execution service.

For the full security model, see [`docs/SECURITY.md`](docs/SECURITY.md).

---

## 📚 Additional Documentation

Want to understand the implementation in more detail?

| Documentation | What you will learn |
|---|---|
| 🏗️ [Architecture](docs/ARCHITECTURE.md) | Internal architecture, pipeline, modules, and verification states. |
| 🔐 [Security](docs/SECURITY.md) | Docker isolation, security controls, and limitations. |
| 🎬 [Demo Guide](docs/DEMO_GUIDE.md) | A guided 5–7 minute technical demonstration. |

---

## 🚀 Future Improvements

The following improvements are planned:

- [ ] Multi-file project analysis and dependency graphs.
- [ ] Multi-language code generation and analysis.
- [ ] Configurable container dependency profiles.
- [ ] Test quality scoring, coverage, and mutation testing.
- [ ] Exportable HTML/PDF reports.
- [ ] Persistent local execution history.
- [ ] Browser-level end-to-end UI automation.

---

## 👨‍💻 Author

**Prasad Nikam**

Computer Science Engineering  
Artificial Intelligence & Machine Learning

- 🐙 GitHub: [@prasadnikam2005](https://github.com/prasadnikam2005)
- 🚀 Project Repository: [SecureCode AI](https://github.com/prasadnikam2005/securecode-ai)

---

<p align="center">

### 💡 Generate Code. Analyze Risks. Verify Results.

**SecureCode AI — Building safer AI-assisted software engineering workflows.**

</p>

---

<sub>Built as an engineering and portfolio project exploring Generative AI, Python software engineering, static security analysis, Docker isolation, and automated testing.</sub>
