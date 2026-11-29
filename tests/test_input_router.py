from __future__ import annotations

import pytest

from utils import input_router as router_mod
from utils.input_router import InputType, RoutedInput, route_input, route_input_dict


class TestShortAndKeywordPrompts:
    @pytest.mark.parametrize("prompt", ["quicksort", "sort", "a", "BFS"])
    def test_short_valid_prompts_route_to_text_prompt(self, prompt: str) -> None:
        routed = route_input(text_prompt=prompt)
        assert routed.input_type == InputType.TEXT_PROMPT
        assert routed.normalized_text == prompt
        assert routed.confidence > 0.0

    @pytest.mark.parametrize(
        "prompt",
        [
            "explain recursion",
            "write a Python function",
            "Sort a list using merge sort",
        ],
    )
    def test_standard_natural_language_prompts(self, prompt: str) -> None:
        routed = route_input(text_prompt=prompt)
        assert routed.input_type == InputType.TEXT_PROMPT
        assert routed.normalized_text == prompt
        assert routed.confidence >= 0.80

    @pytest.mark.parametrize(
        "prompt",
        [
            "explain how def class import and return work in python",
            "write a Python function using def, import json, from typing, and class User",
            "compare try except finally and with import context managers",
        ],
    )
    def test_prompts_with_multiple_code_keywords_route_to_text_prompt(self, prompt: str) -> None:
        routed = route_input(text_prompt=prompt)
        assert routed.input_type == InputType.TEXT_PROMPT
        assert routed.normalized_text == prompt
        assert routed.input_type != InputType.UNKNOWN


class TestCodeAndMixedRouting:
    def test_valid_multiline_python_code_in_code_input(self) -> None:
        code = "import math\n\ndef area(radius: float) -> float:\n    return math.pi * radius * radius\n"
        routed = route_input(code_input=code)
        assert routed.input_type == InputType.CODE_INPUT
        assert routed.confidence == 0.95
        assert "def area(radius: float) -> float:" in routed.normalized_text
        assert "    return math.pi * radius * radius" in routed.normalized_text

    def test_valid_multiline_python_code_submitted_in_text_prompt(self) -> None:
        code = (
            "def fibonacci(n: int) -> int:\n"
            "    if n <= 1:\n"
            "        return n\n"
            "    return fibonacci(n - 1) + fibonacci(n - 2)\n"
        )
        routed = route_input(text_prompt=code)
        assert routed.input_type == InputType.CODE_INPUT
        assert routed.confidence >= 0.80
        assert "    if n <= 1:" in routed.normalized_text

    def test_explicit_code_input_mode_respects_ui_intent_and_priority(self) -> None:
        routed_non_code = route_input(code_input="not valid python syntax just notes")
        assert routed_non_code.input_type == InputType.CODE_INPUT
        assert routed_non_code.confidence == 0.75
        assert "ui intent" in routed_non_code.notes.lower()

        routed_priority = route_input(
            text_prompt="explain recursion",
            code_input="x = 1\ny = 2\nprint(x + y)",
            image_input=object(),
        )
        assert routed_priority.input_type == InputType.CODE_INPUT
        assert routed_priority.confidence == 0.95

    def test_code_input_preserves_first_line_indentation(self) -> None:
        indented = "    def inner():\n        return 42\n"
        routed = route_input(code_input=indented)
        assert routed.input_type == InputType.CODE_INPUT
        assert routed.normalized_text == "    def inner():\n        return 42"

    @pytest.mark.parametrize(
        "mixed_input",
        [
            "fix this bug:\ndef add(a, b):\n    return a - b",
            "write a function using def foo(): return 1 and import os",
            "debug why import json; data = json.loads('{}') raises error",
        ],
    )
    def test_ambiguous_mixed_natural_language_and_code_routes_to_text_prompt(
        self, mixed_input: str
    ) -> None:
        routed = route_input(text_prompt=mixed_input)
        assert routed.input_type == InputType.TEXT_PROMPT
        assert routed.normalized_text == mixed_input
        assert 0.5 < routed.confidence <= 0.90


class TestEmptyUnknownAndRegressions:
    @pytest.mark.parametrize(
        ("text_prompt", "code_input"),
        [
            ("", ""),
            ("   \n\t  ", ""),
            ("", "  \t\n "),
            ("  ", "  "),
        ],
    )
    def test_empty_and_whitespace_inputs(self, text_prompt: str, code_input: str) -> None:
        routed = route_input(text_prompt=text_prompt, code_input=code_input)
        assert routed.input_type == InputType.EMPTY
        assert routed.raw_text == ""
        assert routed.normalized_text == ""
        assert routed.confidence == 1.0

    def test_non_alphanumeric_noise_still_uses_unknown(self) -> None:
        routed = route_input(text_prompt="??? !!! ---")
        assert routed.input_type == InputType.UNKNOWN
        assert routed.confidence < 0.5

    def test_route_input_dict_preserves_schema(self) -> None:
        payload = route_input_dict(text_prompt="quicksort")
        assert isinstance(payload, dict)
        assert payload["input_type"] == InputType.TEXT_PROMPT.value
        assert payload["raw_text"] == "quicksort"
        assert payload["normalized_text"] == "quicksort"
        assert isinstance(payload["confidence"], float)
        assert "notes" in payload
        assert "image_result" in payload

    def test_image_upload_success_and_failure_regression(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            router_mod,
            "image_to_code_candidate",
            lambda _src: {
                "ok": True,
                "text": "    def ok():\n        return 1",
                "error": "",
                "notes": "Extracted text looks code-like.",
                "image_size": "800x400",
                "detected_language": "unknown",
                "confidence": 0.91,
            },
        )
        ok_routed = route_input(image_input=b"dummy")
        assert isinstance(ok_routed, RoutedInput)
        assert ok_routed.input_type == InputType.IMAGE_UPLOAD
        assert ok_routed.normalized_text == "    def ok():\n        return 1"
        assert ok_routed.confidence == pytest.approx(0.91)
        assert ok_routed.image_result is not None

        monkeypatch.setattr(
            router_mod,
            "image_to_code_candidate",
            lambda _src: {
                "ok": False,
                "text": "",
                "error": "Corrupt image.",
                "notes": "Image extraction failed.",
                "image_size": "",
                "detected_language": "unknown",
                "confidence": None,
            },
        )
        err_routed = route_input(image_input=b"bad")
        assert err_routed.input_type == InputType.IMAGE_UPLOAD
        assert err_routed.normalized_text == ""
        assert err_routed.confidence == 0.0
        assert err_routed.notes == "Corrupt image."
