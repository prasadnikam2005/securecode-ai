from __future__ import annotations

import pytest

from modules import code_synthesis as cs
from modules.llm_core import LLMResponse


class TestMarkdownExtractionAndFormatting:
    def test_closed_python_fence(self) -> None:
        raw = "Here is the code:\n```python\ndef add(a, b):\n    return a + b\n```\nDone!"
        assert cs.strip_markdown(raw) == "def add(a, b):\n    return a + b"

    def test_unclosed_fence_preserves_final_line(self) -> None:
        raw = "```python\ndef add(a, b):\n    return a + b"
        assert cs.strip_markdown(raw) == "def add(a, b):\n    return a + b"

    def test_multiple_fenced_blocks_prefer_valid_python(self) -> None:
        raw = (
            "Install deps:\n```bash\npip install something\n```\n"
            "Code:\n```python\nimport math\n\ndef area(r):\n    return math.pi * r * r\n```\n"
        )
        extracted = cs.strip_markdown(raw)
        assert "pip install" not in extracted
        assert "def area(r):" in extracted
        assert "return math.pi * r * r" in extracted

    def test_plain_source_and_indentation_preserved(self) -> None:
        plain = "    def inner():\n        return 42\n\n"
        extracted = cs.strip_markdown(plain)
        assert extracted == "    def inner():\n        return 42"
        formatted = cs.enforce_basic_formatting(extracted)
        assert formatted == "    def inner():\n        return 42\n"


class TestSynthesisAndFixValidation:
    def test_generate_code_valid_and_metadata_distinction(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            cs,
            "call_llm",
            lambda **_kw: LLMResponse(
                ok=True,
                content="```python\ndef square(n: int) -> int:\n    return n * n\n```",
                model="test-model",
                latency_ms=15,
            ),
        )
        meta = cs.generate_code_with_metadata("write a square function")
        assert meta.ok is True
        assert meta.syntax_valid is True
        assert meta.raw_output.startswith("```python")
        assert meta.validated_code == "def square(n: int) -> int:\n    return n * n\n"

        out = cs.generate_code("write a square function")
        assert out == "def square(n: int) -> int:\n    return n * n\n"

    def test_empty_response_raises_runtime_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            cs,
            "call_llm",
            lambda **_kw: LLMResponse(ok=True, content="```python\n```"),
        )
        with pytest.raises(RuntimeError, match="no usable"):
            cs.generate_code("write foo")

    def test_invalid_python_syntax_rejected_not_returned(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            cs,
            "call_llm",
            lambda **_kw: LLMResponse(ok=True, content="def broken(:\n    return 1"),
        )
        meta = cs.generate_code_with_metadata("write broken")
        assert meta.ok is False
        assert meta.syntax_valid is False
        assert meta.validated_code == ""
        assert "syntax" in meta.error.lower()

        with pytest.raises(RuntimeError, match="syntax"):
            cs.generate_code("write broken")

    def test_fix_code_compatible_with_pipeline_caller(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured: dict[str, str] = {}

        def fake_call(**kwargs: str) -> LLMResponse:
            captured["user_message"] = kwargs["user_message"]
            return LLMResponse(ok=True, content="def add(a, b):\n    return a + b")

        monkeypatch.setattr(cs, "call_llm", fake_call)

        fixed = cs.fix_code("def add(a, b):\n    return a - b", "wrong operator")
        assert fixed == "def add(a, b):\n    return a + b\n"
        assert '<untrusted_data label="buggy_code">' in captured["user_message"]
        assert '<untrusted_data label="error_message">' in captured["user_message"]
