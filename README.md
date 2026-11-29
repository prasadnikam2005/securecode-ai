# 🛡️ SecureCode AI

### AI-Powered Python Code Generation, Security Analysis, Debugging & Sandbox Verification

<p align="center">

**Generate. Analyze. Debug. Test. Verify.**

An AI-assisted Python code engineering framework that combines Large Language Models (LLMs), static security analysis, dependency inspection, Docker-based execution isolation, automated debugging, and pytest-based verification.

</p>

<p align="center">

<a href="https://securecode-ai-3mrnr5hapmjstxniau6u5a.streamlit.app/"><strong>🚀 Live Application</strong></a>
&nbsp; • &nbsp;
<a href="https://github.com/prasadnikam2005/securecode-ai"><strong>📂 GitHub Repository</strong></a>

</p>

---

## 📌 Table of Contents

1. [Project Overview](#-project-overview)
2. [Live Application](#-live-application)
3. [Problem Statement](#-problem-statement)
4. [Project Objectives](#-project-objectives)
5. [Key Features](#-key-features)
6. [System Workflow](#-system-workflow)
7. [System Architecture](#️-system-architecture)
8. [Technology Stack](#️-technology-stack)
9. [Project Structure](#-project-structure)
10. [Installation and Local Setup](#-installation-and-local-setup)
11. [How to Use the Application](#-how-to-use-the-application)
12. [Example Demonstrations](#-example-demonstrations)
13. [Docker Sandbox and Security](#-docker-sandbox-and-security)
14. [Testing and Verification](#-testing-and-verification)
15. [Cloud Deployment Architecture](#-cloud-deployment-architecture)
16. [Known Limitations](#️-known-limitations)
17. [Future Enhancements](#-future-enhancements)
18. [Additional Documentation](#-additional-documentation)
19. [Author](#-author)

---

## 🌟 Project Overview

Writing Python code with the help of Generative AI has become increasingly common. However, generating code is only one part of software development.

AI-generated code may contain:

- Syntax errors and runtime exceptions.
- Security vulnerabilities.
- Incorrect dependency declarations.
- Logical errors.
- Poor coding practices.
- Inadequate handling of boundary conditions.

A generated solution may appear correct without being properly tested or verified.

**SecureCode AI addresses this engineering challenge by combining AI-assisted code generation with deterministic analysis, isolated execution, automated debugging and testing.**

It provides a structured workflow in which Python code can be generated or submitted, analyzed for security and quality issues, executed in an isolated Docker environment, debugged, and evaluated using automatically generated pytest test cases.

### Core Engineering Principle

> AI can generate code, but code should earn trust through analysis, isolated execution, and testing.

### Project Scope

SecureCode AI is a personal, local-first engineering and portfolio project developed to explore the integration of Generative AI with Python software engineering and secure code execution.

It is designed as a single-user engineering demonstration application. It is not a production multi-tenant SaaS platform or a security certification system.

---

## 🎯 Problem Statement

Traditional AI-based code generation tools primarily focus on producing source code from natural-language instructions.

However, code generation alone does not establish:

1. Whether the generated code is syntactically valid.
2. Whether required dependencies are available.
3. Whether the code contains known security vulnerabilities.
4. Whether the code executes successfully.
5. Whether runtime errors can be identified and explained.
6. Whether suggested corrections work against relevant test cases.

SecureCode AI explores an integrated workflow to address these concerns through multiple stages of code analysis and verification.

### Project Objectives

- Integrate Large Language Models into Python code generation.
- Support multiple input methods, including text, source code and images.
- Extract Python code from screenshots using OCR.
- Identify imported modules and missing dependencies.
- Perform static security and code-quality analysis.
- Execute submitted code inside an isolated Docker environment.
- Identify runtime errors and generate debugging suggestions.
- Generate automated pytest test cases.
- Evaluate suggested fixes through test execution.
- Present consolidated analysis and verification results through a Streamlit dashboard.

---

## 🌐 Live Application

<badge>Live deployment</badge>

**SecureCode AI is deployed on Streamlit Community Cloud.**

<https://securecode-ai-3mrnr5hapmjstxniau6u5a.streamlit.app/>

The hosted application allows visitors to explore the Streamlit interface and supported code-processing workflows without setting up the complete local development environment.

### Deployment Information

| Configuration | Details |
|---|---|
| Application Name | SecureCode AI |
| Hosting Platform | Streamlit Community Cloud |
| GitHub Repository | `prasadnikam2005/securecode-ai` |
| Deployment Branch | `main` |
| Application Entry Point | `app.py` |
| Python Version | Python 3.12 |
| LLM Provider | Groq API |
| LLM Model | `openai/gpt-oss-120b` |
| Secrets Management | Streamlit Cloud Secrets |

### Cloud vs Local Execution

The hosted environment and local environment do not provide identical capabilities.

The Docker sandbox requires a Docker daemon, which is not available in the Streamlit Community Cloud deployment environment.

| Application Capability | Streamlit Cloud | Local Environment |
|---|---|---|
| Streamlit dashboard | Available | Available |
| Text prompt input | Available | Available |
| Existing Python code input | Available | Available |
| Image upload interface | Available | Available |
| Groq API integration | Depends on valid configured secrets and API availability | Available after API configuration |
| Code generation | Depends on LLM connectivity | Available after API configuration |
| Python AST dependency analysis | Subject to deployment environment | Available |
| Bandit analysis | Depends on installed tool availability | Available with configured tools |
| Pylint analysis | Depends on installed tool availability | Available with configured tools |
| Semgrep analysis | Depends on optional tool availability | Available with local configuration |
| Tesseract OCR processing | Depends on Tesseract availability | Available after installation |
| Docker-isolated code execution | Unavailable | Available with Docker |
| Sandboxed pytest execution | Unavailable | Available with Docker |

**Important cloud execution behaviour:**

- Docker-based code execution is unavailable in the hosted environment.
- The application does not execute submitted code directly on the cloud host as a fallback.
- Sandbox-dependent operations fail closed when Docker is unavailable.
- Consequently, Docker-based dynamic execution and sandboxed pytest verification should be evaluated using the local environment.

This separation preserves the project's fail-closed execution design.

---

## 🔍 Key Features

### 1. 🤖 AI-Powered Python Code Generation

SecureCode AI integrates the Groq API to generate Python code from natural-language instructions.

**Implementation highlights:**

- Natural-language programming instructions.
- Groq API integration.
- `openai/gpt-oss-120b` model configuration.
- LLM response processing.
- Python code extraction.
- Syntax validation.
- Candidate code improvement support.

The generated code is passed through subsequent analysis stages rather than being treated as automatically correct.

### 2. 🖼️ Multimodal Input Processing

The application supports three input modes.

| Input Mode | Description |
|---|---|
| Text Prompt | Generate Python code from natural-language instructions. |
| Paste Code | Submit existing Python source code for analysis. |
| Image Upload | Extract Python code from screenshots using OCR. |

#### OCR-Based Code Extraction

The image-processing workflow uses Tesseract OCR and image preprocessing techniques.

Capabilities include:

- Image validation.
- Image preprocessing.
- Light and dark screenshot handling.
- OCR-based text extraction.
- Position-aware indentation reconstruction.
- OCR confidence evaluation.
- Formatting warnings.

The extracted source can be reviewed before proceeding with code analysis.

### 3. 📦 Intelligent Dependency Analysis

SecureCode AI uses Python Abstract Syntax Trees (AST) to inspect import statements.

**Key capabilities:**

- Extracts imported Python modules.
- Identifies standard-library imports.
- Identifies third-party dependencies.
- Maps common import names to their corresponding PyPI package names.
- Identifies dependency requirements.
- Applies configurable dependency policies.

#### Dependency Policies

| Policy | Description |
|---|---|
| `strict` | Applies strict dependency enforcement. |
| `fallback` | Supports configured standard-library-based fallback handling. |
| `install` | Enables the configured dependency installation policy. |

Dependency installation is controlled through the configured policy. The application does not perform silent dependency installation.

### 4. 🔐 Static Security and Code Quality Analysis

Static analysis examines source code without relying on successful runtime execution.

SecureCode AI integrates the following tools:

| Tool | Purpose |
|---|---|
| Bandit | Identifies common Python security issues. |
| Pylint | Evaluates code quality and potential programming issues. |
| Semgrep | Provides optional rule-based static analysis. |
| Python AST | Supports structural inspection of Python source code. |

Additional implementation capabilities:

- Static security findings.
- Code quality reports.
- Candidate fix syntax validation.
- Static re-analysis after candidate corrections.
- Consolidated analysis results.

Semgrep is an optional local analysis component and its availability depends on the configured installation.

### 5. 🐳 Docker-Based Isolated Code Execution

One of the central engineering components of SecureCode AI is its Docker-based execution sandbox.

Submitted code and generated pytest suites can be executed inside temporary Docker containers rather than directly on the host environment.

#### Sandbox Security Controls

| Security Control | Implementation Purpose |
|---|---|
| Non-root execution | Runs sandbox processes without root privileges. |
| Network isolation | Disables container networking. |
| Read-only root filesystem | Prevents normal writes to the container root filesystem. |
| Dropped capabilities | Reduces available Linux capabilities. |
| No-new-privileges | Prevents privilege escalation through executable privilege mechanisms. |
| Bounded temporary storage | Restricts temporary storage usage. |
| Execution timeout | Limits execution duration. |
| Output limits | Restricts captured execution output. |
| Container cleanup | Removes temporary containers after execution. |
| Fail-closed behaviour | Prevents direct host execution when sandboxing is unavailable. |

These controls reduce execution risks but do not guarantee complete protection against every possible attack.

### 6. 🐞 Automated Debugging and Error Analysis

The debugging component processes runtime errors and generates explanations and candidate corrections.

**Capabilities:**

- Python traceback parsing.
- Runtime error identification.
- Error explanation.
- Potential cause identification.
- AI-assisted fix suggestions.
- Re-execution support.
- Verification status reporting.

A suggested correction is treated as a candidate fix until it passes the configured verification process.

### 7. 🧪 Automated Pytest Generation and Verification

SecureCode AI integrates automated test generation to evaluate submitted code and candidate fixes.

The test-generation workflow supports:

- Normal test cases.
- Boundary-oriented test cases.
- Error-oriented test cases.
- Generated test syntax validation.
- Pytest execution inside the Docker sandbox.
- Test result collection.

#### Test Result Reporting

The application reports relevant test outcomes, including:

- Passed tests.
- Failed tests.
- Skipped tests.
- Errored tests.

**Verification principle:** A generated test passing does not mathematically prove that a program is correct. It provides evidence against the specific test cases executed.

### 8. 📊 Unified Results and Reporting

The Streamlit dashboard consolidates the results of the processing pipeline.

The interface can present:

- Input processing status.
- Generated Python code.
- Dependency analysis.
- Missing dependencies.
- Bandit security findings.
- Semgrep findings, when available.
- Pylint score.
- Runtime execution status.
- Debugging explanations.
- Generated pytest results.
- Candidate fix status.
- Verification outcomes.
- Unified JSON report.

The reporting layer distinguishes between suggested improvements and fixes that have passed the configured verification process.

---

## 🔄 System Workflow

SecureCode AI follows a multi-stage processing pipeline.

### High-Level Workflow

```mermaid
flowchart TD
    A["User Input"] --> B["Input Router"]

    B --> C["Input Classification"]

    C --> D["AI Code Generation"]
    C --> E["Existing Python Code"]
    C --> F["Image Processing / OCR"]

    D --> G["Python Source"]
    E --> G
    F --> G

    G --> H["Syntax Validation"]
    H --> I["Dependency Analysis"]
    I --> J["Static Security Analysis"]

    J --> K["Dependency Policy Gate"]
    K --> L["Docker Sandbox"]

    L --> M["Runtime Analysis"]
    M --> N["Automated Debugger"]

    N --> O["Pytest Test Generator"]
    O --> P["Sandboxed Test Execution"]

    P --> Q["Verification Results"]
    Q --> R["Unified Report Builder"]
    R --> S["Streamlit Dashboard"]
```

### Pipeline Explanation

| Stage | Component | Responsibility |
|---|---|---|
| 01 | Input Router | Identifies the submitted input type. |
| 02 | Code Synthesis | Generates Python code through the configured LLM. |
| 03 | OCR Processor | Extracts source code from uploaded images. |
| 04 | Syntax Validation | Checks Python source syntax. |
| 05 | Dependency Analysis | Identifies imported modules and dependencies. |
| 06 | Static Analysis | Checks security and code quality. |
| 07 | Dependency Policy Gate | Applies the selected dependency policy. |
| 08 | Docker Sandbox | Executes code in an isolated container when available. |
| 09 | Runtime Analysis | Collects execution outcomes and errors. |
| 10 | Debugger | Explains errors and suggests candidate corrections. |
| 11 | Test Generator | Generates pytest test cases. |
| 12 | Verification | Executes tests inside the sandbox when available. |
| 13 | Report Builder | Consolidates pipeline outputs. |
| 14 | Streamlit Dashboard | Displays the results. |

---

## 🏗️ System Architecture

The application is organized into modular components to separate input processing, code generation, analysis, execution, debugging, testing and reporting.

### Architectural Components

| Component | Responsibility |
|---|---|
| Streamlit Application | User interface and application interaction. |
| Input Router | Input classification and routing. |
| Code Synthesis | LLM-based Python code generation. |
| LLM Core | Groq API communication. |
| Image Processor | Image preprocessing and OCR. |
| Dependency Manager | Python import and dependency inspection. |
| Dependency Policy | Dependency enforcement and policy handling. |
| Static Analysis | Security and quality analysis. |
| Dynamic Analysis | Runtime execution orchestration. |
| Sandbox Manager | Docker container configuration and lifecycle management. |
| Debugger | Runtime error analysis and fix suggestions. |
| Test Generator | Pytest test generation and execution orchestration. |
| Report Builder | Consolidated reporting. |

### Architecture Design Considerations

The architecture follows several engineering principles:

1. **Modularity:** Individual responsibilities are separated into modules.
2. **Controlled execution:** Submitted code is routed through the sandbox mechanism.
3. **Fail-closed behaviour:** Sandbox unavailability does not trigger direct host execution.
4. **Separation of concerns:** AI generation and deterministic analysis are distinct stages.
5. **Verification-aware reporting:** Suggested fixes and verified fixes are represented differently.
6. **Testability:** External services and pipeline boundaries can be mocked for automated tests.

---

## 🛠️ Technology Stack

| Category | Technologies |
|---|---|
| Programming Language | Python 3.12 |
| Frontend and User Interface | Streamlit |
| LLM Integration | Groq API |
| LLM Model | `openai/gpt-oss-120b` |
| Code Structure Analysis | Python AST |
| Security Analysis | Bandit, Semgrep |
| Code Quality Analysis | Pylint |
| Execution Isolation | Docker |
| Image Processing | Pillow |
| OCR | Tesseract, pytesseract |
| Automated Testing | Pytest |
| Streamlit Testing | Streamlit AppTest |
| HTTP Communication | HTTPX |
| Version Control | Git |
| Source Code Hosting | GitHub |
| CI | GitHub Actions |
| Deployment | Streamlit Community Cloud |

---

## 📁 Project Structure

The repository is organized into application modules, utilities, tests, documentation and deployment configuration.

```text
securecode-ai/
│
├── app.py
│
├── Dockerfile.sandbox
├── requirements.txt
├── requirements-semgrep.txt
├── pytest.ini
├── .env.example
│
├── .github/
│   └── workflows/
│       └── ci.yml
│
├── docs/
│   ├── ARCHITECTURE.md
│   ├── SECURITY.md
│   └── DEMO_GUIDE.md
│
├── modules/
│   ├── code_synthesis.py
│   ├── debugger.py
│   ├── dynamic_analysis.py
│   ├── llm_core.py
│   ├── pipeline.py
│   ├── static_analysis.py
│   └── test_generator.py
│
├── utils/
│   ├── dependency_manager.py
│   ├── dependency_policy.py
│   ├── image_processor.py
│   ├── input_router.py
│   ├── report_builder.py
│   └── sandbox.py
│
└── tests/
    └── Unit, integration, UI and related test modules
```

### Important Files and Directories

| File / Directory | Description |
|---|---|
| `app.py` | Main Streamlit application entry point. |
| `Dockerfile.sandbox` | Defines the Docker sandbox image. |
| `requirements.txt` | Core Python dependencies. |
| `requirements-semgrep.txt` | Optional Semgrep dependencies. |
| `.env.example` | Environment variable template. |
| `.github/workflows/ci.yml` | GitHub Actions CI configuration. |
| `docs/ARCHITECTURE.md` | Detailed architecture documentation. |
| `docs/SECURITY.md` | Security model and limitations. |
| `docs/DEMO_GUIDE.md` | Application demonstration guide. |
| `modules/code_synthesis.py` | AI code generation. |
| `modules/debugger.py` | Debugging and fix suggestions. |
| `modules/dynamic_analysis.py` | Dynamic execution orchestration. |
| `modules/llm_core.py` | LLM communication. |
| `modules/pipeline.py` | Pipeline orchestration. |
| `modules/static_analysis.py` | Static security and quality analysis. |
| `modules/test_generator.py` | Pytest generation and execution. |
| `utils/dependency_manager.py` | Import and dependency analysis. |
| `utils/dependency_policy.py` | Dependency policy enforcement. |
| `utils/image_processor.py` | OCR and image processing. |
| `utils/input_router.py` | Input classification and routing. |
| `utils/report_builder.py` | Unified report generation. |
| `utils/sandbox.py` | Docker sandbox management. |
| `tests/` | Automated test suite. |

---

## ⚡ Installation and Local Setup

The hosted application is useful for exploring the interface. For complete functionality, including Docker-isolated execution and sandboxed pytest verification, use the local setup.

### Prerequisites

Install the following tools before proceeding.

| Requirement | Purpose |
|---|---|
| Python 3.12 | Application runtime |
| Git | Repository cloning and version control |
| Docker Desktop | Isolated code execution |
| Groq API key | LLM-powered code generation |
| Tesseract OCR | Image-based code extraction |

**Platform note:** The commands below use Windows PowerShell for environment setup. Docker Desktop must be running before executing sandbox integration tests.

### Step 1: Clone the Repository

```bash
git clone https://github.com/prasadnikam2005/securecode-ai.git

cd securecode-ai
```

### Step 2: Create a Virtual Environment

For Windows PowerShell:

```powershell
python -m venv .venv

.\.venv\Scripts\Activate.ps1
```

If PowerShell blocks script execution, configure an appropriate execution policy for your user account before activating the environment.

### Step 3: Install Python Dependencies

Upgrade pip:

```bash
python -m pip install --upgrade pip
```

Install the core requirements:

```bash
python -m pip install -r requirements.txt
```

Optional Semgrep dependencies can be installed separately when required:

```bash
python -m pip install -r requirements-semgrep.txt
```

### Step 4: Configure the Groq API

Create a local `.env` file using the provided template:

```powershell
Copy-Item .env.example .env
```

Add your own Groq API credentials:

```env
GROQ_API_KEY=your_groq_api_key_here
GROQ_MODEL=openai/gpt-oss-120b
GROQ_MAX_TOKENS=2048
```

The values above are configuration examples. Use your own valid API key.

**Security reminder:**

- Never commit your `.env` file.
- Never publish API keys in source code.
- Never share API keys in screenshots or public repositories.
- Use Streamlit Secrets for cloud deployment.

### Step 5: Verify Docker

Start Docker Desktop.

Verify that Docker is available:

```bash
docker version
```

The command should display the Docker client and server information.

### Step 6: Build the Sandbox Image

From the repository root directory:

```bash
docker build -f Dockerfile.sandbox -t securecode-sandbox:latest .
```

Verify that the image is available:

```bash
docker images
```

### Step 7: Install Tesseract OCR

Tesseract is required for image-based source-code extraction.

Install Tesseract OCR for your operating system and ensure its executable is accessible through the system PATH.

Verify the installation:

```bash
tesseract --version
```

### Step 8: Launch SecureCode AI

Run the Streamlit application:

```bash
streamlit run app.py
```

Open the following address in your browser:

```text
http://localhost:8501
```

The local application is now ready to use, subject to the availability of its configured services and tools.

---

## 🧑‍💻 How to Use the Application

SecureCode AI provides three primary input methods.

### Method 1: Text Prompt

Use this mode when you want to generate Python code from a natural-language description.

Example:

```text
Create a Python function that checks whether a given number is prime.
```

The application uses the configured LLM to generate a Python implementation and proceeds with the available analysis stages.

### Method 2: Paste Code

Use this mode when you already have Python code.

Example:

```python
def greet(name: str) -> None:
    print("Hello", name)

greet("SecureCode")
```

Submit the source code and inspect the available dependency, static analysis and execution results.

### Method 3: Image Upload

Use this mode when Python source code is available as a screenshot.

The image-processing component extracts text using OCR and attempts to reconstruct indentation using image coordinates.

Review the extracted source carefully because OCR may introduce errors, particularly in:

- Indentation.
- Special characters.
- Parentheses and brackets.
- Quotes.
- Similar-looking characters.
- Operators and punctuation.

---

## 🧪 Example Demonstrations

The following examples illustrate different capabilities of the application.

### Example 1: Python Code Generation

**Input prompt:**

```text
Create a function that calculates the factorial of a number.
Handle invalid negative inputs appropriately.
```

**What to inspect:**

- Generated Python source.
- Syntax validation.
- Static analysis output.
- Dependency analysis.
- Available execution results.

### Example 2: Existing Code Analysis

**Input code:**

```python
def calculate_average(numbers):
    return sum(numbers) / len(numbers)

values = [10, 20, 30]

print(calculate_average(values))
```

**What to inspect:**

- Python source analysis.
- Runtime behaviour.
- Potential edge cases.
- Debugging suggestions, if applicable.

The example also provides an opportunity to examine what happens when an empty list is supplied.

### Example 3: Security Analysis

**Input code:**

```python
user_input = input("Enter an expression: ")

result = eval(user_input)

print(result)
```

**What to inspect:**

- Bandit security findings.
- Optional Semgrep findings.
- Security explanations.
- Candidate remediation suggestions.

This example demonstrates why dynamically evaluating untrusted input can create security risks.

### Example 4: Runtime Error and Debugging

**Input code:**

```python
def calculate_average(numbers):
    return sum(numbers) / len(numbers)

print(calculate_average([]))
```

**Expected Python behaviour:**

The program raises a `ZeroDivisionError` because the list is empty and its length is zero.

**What to inspect:**

- Runtime traceback.
- Error explanation.
- Suggested correction.
- Re-execution result.
- Test verification status.

### Example 5: Image-Based Code Extraction

Upload a screenshot containing a Python function.

**What to inspect:**

- OCR-extracted source.
- Indentation reconstruction.
- OCR confidence information.
- Formatting warnings.
- Extracted code before analysis.

For a complete walkthrough, refer to [`docs/DEMO_GUIDE.md`](docs/DEMO_GUIDE.md).

---

## 🐳 Docker Sandbox and Security

SecureCode AI uses Docker-based isolation to execute submitted code and generated test suites in a controlled environment.

### Sandbox Configuration

The sandbox applies several execution restrictions:

| Configuration | Security Purpose |
|---|---|
| Non-root user | Reduces privileges available to executed processes. |
| `--network=none` | Disables container networking. |
| `--read-only` | Restricts writes to the container root filesystem. |
| Dropped capabilities | Reduces Linux kernel capabilities. |
| `no-new-privileges` | Prevents privilege escalation through supported mechanisms. |
| Bounded tmpfs | Restricts temporary storage. |
| Execution timeout | Limits the duration of code execution. |
| Output limits | Restricts captured output. |
| Automatic cleanup | Removes temporary execution containers. |

### Fail-Closed Execution

The application follows a fail-closed approach.

If the Docker sandbox cannot be started or is unavailable, submitted code is not executed directly on the host as a fallback.

This is particularly important in the Streamlit Cloud deployment, where a Docker daemon is not available.

### Security Boundaries

Docker isolation reduces risk, but it is not an absolute security guarantee.

The following remain important trust boundaries:

- Host operating system.
- Docker daemon and runtime.
- Container image and installed dependencies.
- Application source code.
- External LLM provider.
- API credentials and configuration.
- Operating-system and Docker vulnerabilities.

SecureCode AI is an engineering demonstration project, not a hardened public code-execution service.

For more details, see [`docs/SECURITY.md`](docs/SECURITY.md).

---

## 🧪 Testing and Verification

Automated testing is used to validate the application's modules, execution behaviour and integration boundaries.

### 1. Run Non-Docker Tests

Run the tests that do not require Docker integration:

```bash
python -m pytest -m "not docker" -q
```

The relevant external service boundaries are mocked where appropriate.

### 2. Run Docker Integration Tests

Docker Desktop and the sandbox image must be available.

```bash
python -m pytest -m docker -v
```

### 3. Run Python Compilation Checks

```bash
python -m py_compile app.py modules/*.py utils/*.py tests/*.py
```

### 4. Run Bandit Security Checks

```bash
python -m bandit -q -r app.py modules utils -lll
```

### 5. Run the Complete Test Suite

```bash
python -m pytest -v
```

The complete test suite may include Docker-dependent tests and therefore requires the appropriate local environment.

### Verification Evidence

The following results were obtained during local project verification:

| Verification Area | Observed Result |
|---|---|
| Non-Docker test suite | 240 passed |
| Docker integration tests | 8 passed |
| Groq API connectivity | Successfully tested |
| Bandit | Real tool execution tested |
| Pylint | Real tool execution tested |
| Semgrep | Local installation tested |
| Tesseract OCR | Real OCR execution tested |
| Docker isolation | Security controls tested |
| GitHub Actions PR CI | Passed |

### Testing Environment and Boundaries

The verification results should be interpreted in the context of the environment in which they were obtained.

- Non-Docker tests were executed locally.
- Docker integration tests were executed using Windows Docker Desktop with its Linux container engine.
- Streamlit UI testing used Streamlit AppTest and mocked pipeline payloads.
- Browser-native DOM end-to-end automation was not completed.
- Optional Semgrep clean-room dependency installation remained unverified because of a PyPI download error during local testing.
- Groq connectivity was tested separately from the cloud deployment configuration.
- Generated pytest cases provide useful verification evidence but cannot guarantee complete program correctness.
- Docker sandbox execution was verified locally; it is not available in the Streamlit Cloud environment.

These distinctions are important when interpreting test results and deployment capabilities.

---

## ☁️ Cloud Deployment Architecture

SecureCode AI is hosted using Streamlit Community Cloud and connected to its GitHub repository.

### Deployment Configuration

```text
GitHub Repository
       |
       v
prasadnikam2005/securecode-ai
       |
       v
Branch: main
       |
       v
Streamlit Community Cloud
       |
       v
app.py
       |
       v
Streamlit Application
       |
       +---- Groq API
       |
       +---- Input Processing
       |
       +---- Static Analysis
       |
       +---- Reporting
```

### Environment Variables and Secrets

The cloud application uses Streamlit Secrets for sensitive configuration.

Expected configuration keys:

```toml
GROQ_API_KEY = "your_groq_api_key"
GROQ_MODEL = "openai/gpt-oss-120b"
GROQ_MAX_TOKENS = "2048"
```

Use valid credentials in the Streamlit Cloud Secrets interface. Never add actual credentials to this README or the public repository.

### Deployment Limitations

Streamlit Community Cloud does not provide the Docker daemon required by the project's sandbox architecture.

Therefore:

- The application interface can be hosted.
- LLM integration depends on valid secrets and external API availability.
- Static analysis depends on installed tools.
- OCR depends on Tesseract availability.
- Docker-isolated execution is unavailable.
- Sandboxed pytest execution is unavailable.
- The application must retain its fail-closed behaviour.

For complete execution and sandbox verification, use the local setup.

---

## ⚠️ Known Limitations

The following limitations are relevant to the current implementation.

| Area | Limitation |
|---|---|
| Cloud execution | Docker sandbox execution is unavailable on Streamlit Community Cloud. |
| Test execution | Sandboxed pytest execution requires a local Docker environment. |
| OCR | Extraction quality depends on image clarity and formatting. |
| LLM output | Generated code may contain logical or implementation errors. |
| Static analysis | Tool findings depend on the installed tools and configured rules. |
| Semgrep | Optional clean-room dependency installation was not fully verified. |
| Automated tests | Generated tests do not prove formal correctness. |
| UI testing | Browser-native DOM automation was not completed. |
| Security | Docker isolation reduces risk but does not eliminate all threats. |
| Production readiness | The application is not designed as a hardened multi-user production execution service. |

These limitations are documented to distinguish demonstrated functionality from capabilities that remain environment-dependent or unverified.

---

## 🚀 Future Enhancements

The following improvements are potential future development directions:

- [ ] Multi-file Python project analysis.
- [ ] Dependency graph visualization.
- [ ] Multi-language code generation and analysis.
- [ ] Configurable container dependency profiles.
- [ ] Test coverage analysis.
- [ ] Test quality scoring.
- [ ] Mutation testing integration.
- [ ] Exportable HTML and PDF reports.
- [ ] Persistent local execution history.
- [ ] Browser-level end-to-end UI automation.
- [ ] Additional static analysis integrations.
- [ ] Improved OCR accuracy and code reconstruction.

---

## 📚 Additional Documentation

The repository includes separate technical documentation for deeper implementation details.

| Document | Description |
|---|---|
| [Architecture Documentation](docs/ARCHITECTURE.md) | Detailed architecture, component responsibilities, pipeline design and verification states. |
| [Security Documentation](docs/SECURITY.md) | Docker sandbox configuration, security controls, execution restrictions and limitations. |
| [Demo Guide](docs/DEMO_GUIDE.md) | Guided application walkthrough, demonstration scenarios, local setup and cloud-versus-local behaviour. |

### Useful Links

- **Live Application:** https://securecode-ai-3mrnr5hapmjstxniau6u5a.streamlit.app/
- **GitHub Repository:** https://github.com/prasadnikam2005/securecode-ai
- **GitHub Issues:** https://github.com/prasadnikam2005/securecode-ai/issues

---

## 👨‍💻 Author

**Prasad Nikam**

Computer Science Engineering  
Artificial Intelligence & Machine Learning

- GitHub Profile: [@prasadnikam2005](https://github.com/prasadnikam2005)
- Project Repository: [SecureCode AI](https://github.com/prasadnikam2005/securecode-ai)
- Live Application: [SecureCode AI — Streamlit Cloud](https://securecode-ai-3mrnr5hapmjstxniau6u5a.streamlit.app/)

---

<p align="center">

## 💡 Generate Code. Analyze Risks. Verify Results.

**SecureCode AI**

*Exploring safer and more reliable AI-assisted software engineering workflows.*

</p>

---

<p align="center">
<sub>Developed as a personal engineering and portfolio project exploring Generative AI, Python software engineering, static security analysis, Docker-based execution isolation, automated debugging and software testing.</sub>
</p>
