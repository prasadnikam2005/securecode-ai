from __future__ import annotations

import ast
import importlib.util
import sys
import sysconfig
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple


# Explicit import-name -> PyPI distribution mapping for common mismatched packages.
IMPORT_TO_PYPI_MAP: Dict[str, str] = {
    "PIL": "Pillow",
    "cv2": "opencv-python",
    "yaml": "PyYAML",
    "sklearn": "scikit-learn",
    "bs4": "beautifulsoup4",
    "dotenv": "python-dotenv",
    "Crypto": "pycryptodome",
    "fitz": "PyMuPDF",
    "jwt": "PyJWT",
    "serial": "pyserial",
    "dateutil": "python-dateutil",
    "magic": "python-magic",
    "git": "GitPython",
    "docx": "python-docx",
    "pptx": "python-pptx",
    "wx": "wxPython",
}

_IMPORT_TO_PYPI_LOWER: Dict[str, str] = {k.lower(): v for k, v in IMPORT_TO_PYPI_MAP.items()}

_FALLBACK_STDLIB_MODULES: Set[str] = {
    "abc", "argparse", "ast", "asyncio", "base64", "collections", "contextlib",
    "copy", "csv", "ctypes", "dataclasses", "datetime", "decimal", "enum",
    "errno", "functools", "getpass", "glob", "gzip", "hashlib", "hmac", "html",
    "http", "importlib", "inspect", "io", "itertools", "json", "logging",
    "math", "multiprocessing", "operator", "os", "pathlib", "pickle",
    "platform", "pprint", "queue", "random", "re", "secrets", "shlex",
    "shutil", "signal", "socket", "sqlite3", "ssl", "stat", "statistics",
    "string", "struct", "subprocess", "sys", "sysconfig", "tempfile", "textwrap",
    "threading", "time", "traceback", "types", "typing", "unittest", "urllib",
    "uuid", "warnings", "weakref", "xml", "zipfile", "zlib",
}


@dataclass
class DependencyReport:
    imported_modules: List[str]
    stdlib_modules: List[str]
    third_party_modules: List[str]
    missing_modules: List[str]
    install_command: str = ""
    notes: List[str] = None
    package_mappings: Dict[str, str] = None
    syntax_error: Optional[str] = None

    def to_dict(self) -> Dict[str, object]:
        data = asdict(self)
        if data["notes"] is None:
            data["notes"] = []
        if data["package_mappings"] is None:
            data["package_mappings"] = {}
        return data


def _normalize_module_name(module_name: str) -> str:
    return module_name.split(".")[0].strip()


def resolve_pypi_package(module_name: str) -> Tuple[str, bool]:
    """
    Resolve an import root name to a PyPI distribution name when known.
    Returns (package_name, is_known_mapping).
    """
    normalized = _normalize_module_name(module_name)
    if normalized in IMPORT_TO_PYPI_MAP:
        return IMPORT_TO_PYPI_MAP[normalized], True
    lowered = normalized.lower()
    if lowered in _IMPORT_TO_PYPI_LOWER:
        return _IMPORT_TO_PYPI_LOWER[lowered], True
    return normalized, False


def _extract_imports_with_status(code: str) -> Tuple[Set[str], Optional[str]]:
    if not code or not code.strip():
        return set(), None

    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        detail = f"Line {exc.lineno}: {exc.msg}" if exc.lineno else str(exc.msg)
        return set(), f"SyntaxError while parsing imports ({detail})"

    imported: Set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = _normalize_module_name(alias.name)
                if root:
                    imported.add(root)
        elif isinstance(node, ast.ImportFrom):
            # Relative imports (level > 0) reference local package modules, not external PyPI deps.
            if getattr(node, "level", 0) and node.level > 0:
                continue
            if node.module:
                root = _normalize_module_name(node.module)
                if root:
                    imported.add(root)

    return imported, None


def extract_imports(code: str) -> Set[str]:
    """
    Extract top-level imported module names from Python code without executing it.
    """
    imported, _err = _extract_imports_with_status(code)
    return imported


def _is_path_under_dir(candidate: Path, root: Optional[str]) -> bool:
    if not root:
        return False
    try:
        candidate.resolve().relative_to(Path(root).resolve())
        return True
    except (ValueError, OSError):
        return False


def is_stdlib_module(module_name: str) -> bool:
    """
    Identify standard library modules using sys.stdlib_module_names when available,
    with sys.builtin_module_names and sysconfig path fallback.
    """
    module_name = _normalize_module_name(module_name)
    if not module_name:
        return False

    if module_name in sys.builtin_module_names:
        return True

    stdlib_names = getattr(sys, "stdlib_module_names", None)
    if stdlib_names is not None:
        return module_name in stdlib_names

    if module_name in _FALLBACK_STDLIB_MODULES:
        return True

    try:
        spec = importlib.util.find_spec(module_name)
    except (ImportError, ValueError, AttributeError):
        return False

    if spec is None or not spec.origin or spec.origin in ("built-in", "frozen"):
        return bool(spec and spec.origin in ("built-in", "frozen"))

    origin_path = Path(spec.origin)
    paths = sysconfig.get_paths()
    purelib = paths.get("purelib")
    platlib = paths.get("platlib")
    if _is_path_under_dir(origin_path, purelib) or _is_path_under_dir(origin_path, platlib):
        return False

    stdlib_dir = paths.get("stdlib")
    platstdlib_dir = paths.get("platstdlib")
    return _is_path_under_dir(origin_path, stdlib_dir) or _is_path_under_dir(
        origin_path, platstdlib_dir
    )


def is_module_available(module_name: str) -> bool:
    module_name = _normalize_module_name(module_name)
    if not module_name:
        return False
    try:
        return importlib.util.find_spec(module_name) is not None
    except (ImportError, ValueError, AttributeError):
        return False


def build_install_command(missing_modules: List[str]) -> str:
    if not missing_modules:
        return ""
    packages = sorted(
        {resolve_pypi_package(mod)[0] for mod in missing_modules if _normalize_module_name(mod)}
    )
    if not packages:
        return ""
    return f"{sys.executable} -m pip install " + " ".join(packages)


def analyze_dependencies(code: str) -> DependencyReport:
    """
    Analyze code imports and detect missing external dependencies safely without executing code.
    """
    imported_set, syntax_err = _extract_imports_with_status(code)
    imported_modules = sorted(imported_set)

    stdlib_modules: List[str] = []
    third_party_modules: List[str] = []
    missing_modules: List[str] = []
    package_mappings: Dict[str, str] = {}
    unmapped_missing: List[str] = []

    for module in imported_modules:
        if is_stdlib_module(module):
            stdlib_modules.append(module)
        else:
            third_party_modules.append(module)
            pkg_name, is_known = resolve_pypi_package(module)
            if not is_module_available(module):
                missing_modules.append(module)
                package_mappings[module] = pkg_name
                if not is_known:
                    unmapped_missing.append(module)
            elif is_known:
                package_mappings[module] = pkg_name

    notes: List[str] = []
    if syntax_err:
        notes.append(syntax_err)
    if missing_modules:
        notes.append("Some external dependencies are missing in the current environment.")
        if unmapped_missing:
            notes.append(
                "PyPI distribution names for unmapped imports are best-effort guesses: "
                + ", ".join(sorted(unmapped_missing))
            )
    elif third_party_modules:
        notes.append("All detected third-party imports appear to be available.")

    return DependencyReport(
        imported_modules=imported_modules,
        stdlib_modules=sorted(stdlib_modules),
        third_party_modules=sorted(third_party_modules),
        missing_modules=sorted(set(missing_modules)),
        install_command=build_install_command(missing_modules),
        notes=notes,
        package_mappings=package_mappings,
        syntax_error=syntax_err,
    )


def dependency_summary(code: str) -> Dict[str, object]:
    """
    Dict-friendly wrapper for UI/pipeline usage.
    """
    return analyze_dependencies(code).to_dict()