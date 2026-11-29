from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from utils import dependency_manager as dm
from utils.dependency_manager import (
    analyze_dependencies,
    build_install_command,
    dependency_summary,
    extract_imports,
    is_stdlib_module,
)


class TestImportExtractionAndClassification:
    def test_standard_library_imports_detected_via_stdlib_names(self) -> None:
        code = (
            "import os\n"
            "import json\n"
            "from pathlib import Path\n"
            "import pwd\n"  # Unix stdlib module must still be stdlib on Windows via sys.stdlib_module_names
        )
        report = analyze_dependencies(code)
        assert sorted(report.imported_modules) == ["json", "os", "pathlib", "pwd"]
        assert sorted(report.stdlib_modules) == ["json", "os", "pathlib", "pwd"]
        assert report.third_party_modules == []
        assert report.missing_modules == []
        assert report.syntax_error is None

    def test_installed_third_party_packages_classified_correctly(self) -> None:
        code = "import pytest\nfrom PIL import Image\n"
        report = analyze_dependencies(code)
        assert "pytest" in report.third_party_modules
        assert "pytest" not in report.stdlib_modules
        assert "pytest" not in report.missing_modules

    def test_missing_imports_detected(self) -> None:
        code = "import totally_nonexistent_pkg_xyz123\nfrom another_missing_pkg import Thing\n"
        report = analyze_dependencies(code)
        assert sorted(report.missing_modules) == [
            "another_missing_pkg",
            "totally_nonexistent_pkg_xyz123",
        ]
        assert "another_missing_pkg" in report.third_party_modules
        assert "totally_nonexistent_pkg_xyz123" in report.third_party_modules
        assert "pip install" in report.install_command

    def test_aliases_dotted_and_multiple_imports_on_one_line(self) -> None:
        code = (
            "import os as operating_sys, sys as system_mod, nonexistent_alpha as na\n"
            "import urllib.request as req\n"
            "from sklearn.model_selection import train_test_split as tts\n"
        )
        extracted = extract_imports(code)
        assert extracted == {"os", "sys", "nonexistent_alpha", "urllib", "sklearn"}

        report = analyze_dependencies(code)
        assert sorted(report.stdlib_modules) == ["os", "sys", "urllib"]
        assert "nonexistent_alpha" in report.missing_modules
        assert "operating_sys" not in report.imported_modules
        assert "tts" not in report.imported_modules

    def test_relative_imports_are_ignored_as_local(self) -> None:
        code = (
            "from . import helper\n"
            "from .submod import func\n"
            "from ..shared.utils import clean\n"
            "import json\n"
        )
        report = analyze_dependencies(code)
        assert report.imported_modules == ["json"]
        assert report.stdlib_modules == ["json"]
        assert report.third_party_modules == []
        assert report.missing_modules == []

    def test_common_import_to_pypi_mappings(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(dm, "is_module_available", lambda _mod: False)
        code = "import PIL\nimport cv2\nimport yaml\nimport sklearn\n"
        report = analyze_dependencies(code)

        assert sorted(report.missing_modules) == ["PIL", "cv2", "sklearn", "yaml"]
        assert report.package_mappings == {
            "PIL": "Pillow",
            "cv2": "opencv-python",
            "yaml": "PyYAML",
            "sklearn": "scikit-learn",
        }
        cmd = build_install_command(report.missing_modules)
        assert "Pillow" in cmd
        assert "opencv-python" in cmd
        assert "PyYAML" in cmd
        assert "scikit-learn" in cmd
        assert " PIL" not in cmd

    def test_unmapped_import_adds_uncertainty_note(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(dm, "is_module_available", lambda _mod: False)
        report = analyze_dependencies("import custom_unmapped_pkg\n")
        assert report.missing_modules == ["custom_unmapped_pkg"]
        assert any("best-effort" in note.lower() for note in report.notes)

    def test_syntax_errors_are_reported_not_silently_ignored(self) -> None:
        bad_code = "def broken(:\n    import requests\n"
        summary = dependency_summary(bad_code)
        assert summary["syntax_error"] is not None
        assert "syntaxerror" in str(summary["syntax_error"]).lower()
        assert any("syntaxerror" in str(n).lower() for n in summary["notes"])

    def test_does_not_execute_submitted_code_during_discovery(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        marker = tmp_path / "pwned.txt"
        evil_mod = tmp_path / "evil_side_effect_mod.py"
        evil_mod.write_text(
            f"from pathlib import Path\nPath({str(marker)!r}).write_text('EXECUTED')\n",
            encoding="utf-8",
        )
        monkeypatch.syspath_prepend(str(tmp_path))

        code = "import evil_side_effect_mod\n"
        report = analyze_dependencies(code)
        assert "evil_side_effect_mod" in report.third_party_modules
        assert report.missing_modules == []
        assert not marker.exists()

    def test_stdlib_fallback_when_stdlib_module_names_unavailable(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        fake_sys = SimpleNamespace(
            builtin_module_names=sys.builtin_module_names,
            executable=sys.executable,
        )
        monkeypatch.setattr(dm, "sys", fake_sys)
        monkeypatch.setattr(dm, "_FALLBACK_STDLIB_MODULES", set())

        # A module resolved from site-packages (purelib) must NOT be treated as stdlib
        pytest_spec = importlib.util.find_spec("pytest")
        assert pytest_spec is not None
        assert is_stdlib_module("pytest") is False

        # Even if a fake module sits outside a literal 'site-packages' dir name, sysconfig
        # stdlib path check ensures non-stdlib custom dirs aren't misclassified as stdlib.
        custom_file = tmp_path / "custom_lib.py"
        custom_file.write_text("x = 1\n", encoding="utf-8")
        monkeypatch.setattr(
            importlib.util,
            "find_spec",
            lambda name: SimpleNamespace(origin=str(custom_file)) if name == "custom_lib" else None,
        )
        assert is_stdlib_module("custom_lib") is False
