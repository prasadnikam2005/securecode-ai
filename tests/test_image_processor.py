from __future__ import annotations

import io
import os
import shutil
from types import SimpleNamespace
from typing import Any, Dict, Tuple

import pytest
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from utils import image_processor as ocr_mod
from utils.image_processor import (
    clean_extracted_text,
    extract_text_from_image,
    image_to_code_candidate,
    load_image,
    preprocess_image,
)


def _make_code_image_bytes(
    size: Tuple[int, int] = (600, 200),
    bg: Tuple[int, int, int] = (250, 250, 250),
    fg: Tuple[int, int, int] = (20, 20, 20),
    fmt: str = "PNG",
) -> bytes:
    img = Image.new("RGB", size, color=bg)
    draw = ImageDraw.Draw(img)
    draw.rectangle([20, 30, size[0] - 20, 50], fill=fg)
    draw.rectangle([40, 70, size[0] - 40, 90], fill=fg)
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


def _median_gray(img: Image.Image) -> float:
    hist = img.convert("L").histogram()
    total = sum(hist)
    midpoint = total / 2.0
    acc = 0
    for idx, count in enumerate(hist[:256]):
        acc += count
        if acc >= midpoint:
            return float(idx)
    return 255.0


class TestStreamLoadingAndValidation:
    def test_seekable_stream_at_nonzero_offset_is_rewound(self) -> None:
        raw = _make_code_image_bytes(size=(320, 120))
        stream = io.BytesIO(raw)
        stream.seek(len(raw))  # simulate previously consumed stream

        loaded = load_image(stream)
        assert loaded.size == (320, 120)

    def test_non_seekable_stream_is_handled_gracefully(self) -> None:
        raw = _make_code_image_bytes(size=(300, 110))

        class _NonSeekableStream:
            def __init__(self, data: bytes) -> None:
                self._data = data
                self.name = "screenshot.png"

            def seekable(self) -> bool:
                return False

            def seek(self, *_args: Any) -> int:
                raise io.UnsupportedOperation("non-seekable")

            def read(self) -> bytes:
                return self._data

        loaded = load_image(_NonSeekableStream(raw))
        assert loaded.size == (300, 110)

    def test_corrupt_and_unsupported_inputs_return_structured_errors(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
    ) -> None:
        fake_pytesseract = SimpleNamespace(
            image_to_string=lambda *_args, **_kwargs: "should not run",
        )
        monkeypatch.setattr(ocr_mod, "pytesseract", fake_pytesseract)

        corrupt = extract_text_from_image(io.BytesIO(b"definitely not a valid image"))
        assert corrupt["ok"] is False
        assert corrupt["text"] == ""
        assert corrupt["confidence"] is None
        assert "corrupt" in corrupt["error"].lower() or "unsupported" in corrupt["error"].lower()

        empty = extract_text_from_image(b"")
        assert empty["ok"] is False
        assert "empty" in empty["error"].lower()

        gif_buf = io.BytesIO()
        Image.new("RGB", (40, 40), color=(255, 255, 255)).save(gif_buf, format="GIF")
        gif_buf.seek(0)
        unsupported_fmt = extract_text_from_image(gif_buf)
        assert unsupported_fmt["ok"] is False
        assert "unsupported" in unsupported_fmt["error"].lower()

        bad_ext_file = tmp_path / "notes.txt"
        bad_ext_file.write_bytes(_make_code_image_bytes())
        unsupported_ext = extract_text_from_image(str(bad_ext_file))
        assert unsupported_ext["ok"] is False
        assert "extension" in unsupported_ext["error"].lower()


class TestLuminanceAndUpscalingPreprocessing:
    def test_light_background_keeps_light_polarity(self) -> None:
        light_img = Image.open(
            io.BytesIO(
                _make_code_image_bytes(
                    size=(1200, 600),
                    bg=(248, 248, 248),
                    fg=(15, 15, 15),
                )
            )
        )
        processed = preprocess_image(light_img)
        assert processed.mode == "L"
        assert processed.size == (1200, 600)
        assert _median_gray(processed) >= 200.0

    def test_dark_background_is_inverted_for_ocr(self) -> None:
        dark_img = Image.open(
            io.BytesIO(
                _make_code_image_bytes(
                    size=(1100, 550),
                    bg=(24, 26, 31),
                    fg=(220, 225, 230),
                )
            )
        )
        assert _median_gray(dark_img) < 60.0

        processed = preprocess_image(dark_img)
        assert processed.mode == "L"
        assert _median_gray(processed) >= 180.0

    def test_small_text_image_is_upscaled(self) -> None:
        small_img = Image.open(
            io.BytesIO(_make_code_image_bytes(size=(240, 80), bg=(255, 255, 255), fg=(0, 0, 0)))
        )
        processed = preprocess_image(small_img)
        assert processed.width > small_img.width
        assert processed.height > small_img.height
        assert processed.width == 240 * 3
        assert processed.height == 80 * 3


class TestOcrExecutionAndErrorHandling:
    def test_missing_pytesseract_module_returns_explicit_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(ocr_mod, "pytesseract", None)
        res = extract_text_from_image(_make_code_image_bytes())
        assert res["ok"] is False
        assert res["confidence"] is None
        assert "pytesseract" in res["error"].lower()

    def test_missing_tesseract_executable_returns_explicit_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        class _MissingTesseractError(Exception):
            pass

        def raise_missing(*_args: Any, **_kwargs: Any) -> str:
            raise _MissingTesseractError("tesseract is not installed or it's not in your PATH")

        fake_pytesseract = SimpleNamespace(
            TesseractNotFoundError=_MissingTesseractError,
            image_to_string=raise_missing,
        )
        monkeypatch.setattr(ocr_mod, "pytesseract", fake_pytesseract)

        res = extract_text_from_image(_make_code_image_bytes())
        assert res["ok"] is False
        assert res["confidence"] is None
        assert "tesseract" in res["error"].lower()
        assert "unavailable" in res["notes"].lower()

    def test_ocr_engine_exception_returns_structured_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def raise_engine_error(*_args: Any, **_kwargs: Any) -> str:
            raise RuntimeError("Tesseract crashed with exit status 1")

        fake_pytesseract = SimpleNamespace(image_to_string=raise_engine_error)
        monkeypatch.setattr(ocr_mod, "pytesseract", fake_pytesseract)

        res = extract_text_from_image(_make_code_image_bytes())
        assert res["ok"] is False
        assert res["confidence"] is None
        assert "crashed" in res["error"].lower()

    def test_empty_ocr_output_handling(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake_pytesseract = SimpleNamespace(
            image_to_string=lambda *_args, **_kwargs: "\n  \x0c  \n",
        )
        monkeypatch.setattr(ocr_mod, "pytesseract", fake_pytesseract)

        res = image_to_code_candidate(_make_code_image_bytes())
        assert res["ok"] is True
        assert res["text"] == ""
        assert res["confidence"] is None
        assert "empty" in res["notes"].lower()
        assert "no usable text" in res["notes"].lower()

    def test_preserves_indentation_line_breaks_and_reports_confidence(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        captured_configs: Dict[str, Any] = {}

        def fake_image_to_string(_img: Image.Image, config: str = "") -> str:
            captured_configs["config"] = config
            return "\r\n    def add(a, b):\r\n        return a + b\r\n\x0c"

        def fake_image_to_data(*_args: Any, **_kwargs: Any) -> Dict[str, Any]:
            return {
                "text": ["", "def", "add(a,", "b):", "return", "a", "+", "b"],
                "conf": ["-1", "55", "60", "58", "62", "59", "61", "60"],
            }

        fake_pytesseract = SimpleNamespace(
            Output=SimpleNamespace(DICT="dict"),
            image_to_string=fake_image_to_string,
            image_to_data=fake_image_to_data,
        )
        monkeypatch.setattr(ocr_mod, "pytesseract", fake_pytesseract)

        res = extract_text_from_image(_make_code_image_bytes())
        assert res["ok"] is True
        assert res["text"] == "    def add(a, b):\n        return a + b"
        assert "preserve_interword_spaces=1" in captured_configs["config"]
        assert res["confidence"] == pytest.approx(0.5929, abs=1e-4)
        assert "low ocr confidence" in res["notes"].lower()

    def test_does_not_invent_confidence_when_data_unavailable(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_pytesseract = SimpleNamespace(
            image_to_string=lambda *_args, **_kwargs: "def f():\n    return 1\n",
        )
        monkeypatch.setattr(ocr_mod, "pytesseract", fake_pytesseract)

        res = extract_text_from_image(_make_code_image_bytes())
        assert res["ok"] is True
        assert res["confidence"] is None
        assert "unavailable" in res["notes"].lower()

    def test_clean_extracted_text_preserves_leading_indentation(self) -> None:
        raw = "\n\n    if x:\r\n        print(“ok’)\r\n\n"
        assert clean_extracted_text(raw) == "    if x:\n        print(\"ok')"


def _find_monospace_font(size: int) -> Any:
    candidates = [
        "C:/Windows/Fonts/consola.ttf",
        "C:/Windows/Fonts/cour.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return None


def _require_real_tesseract_and_font(font_name: str = "consola.ttf", size: int = 24) -> Any:
    if ocr_mod.pytesseract is None:
        pytest.skip("pytesseract not installed")
    cmd = getattr(ocr_mod.pytesseract.pytesseract, "tesseract_cmd", "tesseract")
    if cmd == "tesseract" and shutil.which("tesseract") is None:
        pytest.skip("Tesseract OCR binary not available on PATH")
    preferred = f"C:/Windows/Fonts/{font_name}"
    if os.path.exists(preferred):
        return ImageFont.truetype(preferred, size)
    fallback = _find_monospace_font(size)
    if fallback is None:
        pytest.skip("No TrueType monospace font available")
    return fallback


def _render_code_png(
    code: str,
    *,
    font: Any,
    margin: Tuple[int, int] = (60, 40),
    bg: Tuple[int, int, int] = (255, 255, 255),
    fg: Tuple[int, int, int] = (15, 15, 15),
    blur_radius: float = 0.0,
) -> bytes:
    dummy = Image.new("RGB", (10, 10), bg)
    bbox = ImageDraw.Draw(dummy).multiline_textbbox(margin, code, font=font, spacing=10)
    width = bbox[2] + margin[0]
    height = bbox[3] + margin[1]
    img = Image.new("RGB", (width, height), bg)
    ImageDraw.Draw(img).multiline_text(margin, code, fill=fg, font=font, spacing=10)
    if blur_radius > 0.0:
        img = img.filter(ImageFilter.GaussianBlur(radius=blur_radius))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class TestPositionalReconstructionGuards:
    def test_preserves_existing_engine_indentation_over_positional_guess(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        raw_indented = "def outer():\n    x = 1\n        # custom spacing"
        fake_pytesseract = SimpleNamespace(
            Output=SimpleNamespace(DICT="dict"),
            image_to_string=lambda *_a, **_kw: raw_indented,
            image_to_data=lambda *_a, **_kw: {
                "level": [5, 5, 5],
                "text": ["def outer():", "x = 1", "# custom spacing"],
                "left": [10, 10, 10],
                "top": [10, 40, 70],
                "width": [120, 60, 140],
                "height": [20, 20, 20],
                "block_num": [1, 1, 1],
                "par_num": [1, 1, 1],
                "line_num": [1, 2, 3],
                "conf": ["95", "95", "95"],
            },
        )
        monkeypatch.setattr(ocr_mod, "pytesseract", fake_pytesseract)

        res = extract_text_from_image(_make_code_image_bytes())
        assert res["ok"] is True
        assert res["text"] == raw_indented

    def test_inconsistent_line_heights_emit_explicit_formatting_warning(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        raw_flat = "def f():\nreturn 1"
        fake_pytesseract = SimpleNamespace(
            Output=SimpleNamespace(DICT="dict"),
            image_to_string=lambda *_a, **_kw: raw_flat,
            image_to_data=lambda *_a, **_kw: {
                "level": [5, 5],
                "text": ["def f():", "return 1"],
                "left": [20, 60],
                "top": [10, 80],
                "width": [100, 100],
                "height": [12, 48],  # ratio 4.0 > MAX_LINE_HEIGHT_RATIO
                "block_num": [1, 1],
                "par_num": [1, 1],
                "line_num": [1, 2],
                "conf": ["92", "92"],
            },
        )
        monkeypatch.setattr(ocr_mod, "pytesseract", fake_pytesseract)

        res = extract_text_from_image(_make_code_image_bytes())
        assert res["ok"] is True
        assert res["text"] == raw_flat
        assert "indentation could not be reconstructed" in res["notes"].lower()

    def test_formatting_warning_surfaces_in_router_and_ui_hints(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from utils.input_router import InputType, route_input

        fake_pytesseract = SimpleNamespace(
            Output=SimpleNamespace(DICT="dict"),
            image_to_string=lambda *_a, **_kw: "def f():\nreturn 1",
            image_to_data=lambda *_a, **_kw: {
                "level": [5, 5],
                "text": ["def f():", "return 1"],
                "left": [20, 60],
                "top": [10, 40],
                "width": [100, 100],
                "height": [20, 20],
                "block_num": [1, 1],
                "par_num": [1, 1],
                "line_num": [1, 2],
                "conf": ["40", "45"],
            },
        )
        monkeypatch.setattr(ocr_mod, "pytesseract", fake_pytesseract)

        routed = route_input(image_input=_make_code_image_bytes())
        assert routed.input_type == InputType.IMAGE_UPLOAD
        assert routed.normalized_text == "def f():\nreturn 1"
        assert "indentation could not be reconstructed" in routed.notes.lower()


class TestRealTesseractSyntheticCodeScreenshots:
    def test_unindented_code_preserves_order_without_extra_indentation(self) -> None:
        font = _require_real_tesseract_and_font("consola.ttf", 22)
        code = "alpha = 12\nbeta = 24\nprint(alpha + beta)"
        png = _render_code_png(code, font=font, margin=(40, 30))

        res = extract_text_from_image(png)
        assert res["ok"] is True
        lines = res["text"].splitlines()
        assert len(lines) == 3
        assert all(not line.startswith(" ") for line in lines)
        assert "alpha" in lines[0]
        assert "beta" in lines[1]
        assert "print(" in lines[2]

    def test_one_level_indentation_on_light_background(self) -> None:
        font = _require_real_tesseract_and_font("consola.ttf", 24)
        code = "def double_value(num):\n    return num * 2"
        png = _render_code_png(code, font=font, margin=(50, 40), bg=(250, 250, 250), fg=(15, 15, 15))

        res = extract_text_from_image(png)
        assert res["ok"] is True
        assert res["confidence"] is not None and res["confidence"] >= 0.70
        lines = res["text"].splitlines()
        assert len(lines) == 2
        assert lines[0].startswith("def ")
        assert lines[1].startswith("    return ")
        assert "preserved python indentation" in res["notes"].lower()

    def test_nested_indentation_blank_line_comments_and_wide_margin(self) -> None:
        font = _require_real_tesseract_and_font("consola.ttf", 24)
        code = (
            "def filter_positive(nums):\n"
            "    out = []\n"
            "    # collect positives\n"
            "    for n in nums:\n"
            "        if n > 0:\n"
            "            out.append(n)\n"
            "\n"
            "    return out"
        )
        png = _render_code_png(code, font=font, margin=(140, 70))

        res = extract_text_from_image(png)
        assert res["ok"] is True
        assert res["confidence"] is not None and res["confidence"] >= 0.70
        lines = res["text"].splitlines()
        assert lines[0].startswith("def ")
        assert lines[1].startswith("    ") and not lines[1].startswith("     ")
        assert lines[2].startswith("    #")
        assert lines[3].startswith("    for ")
        assert lines[4].startswith("        if ")
        assert lines[5].startswith("            out.append")
        assert lines[6] == ""
        assert lines[7].startswith("    return out")

    def test_dark_background_multiline_expression_and_inline_comment(self) -> None:
        font = _require_real_tesseract_and_font("cour.ttf", 22)
        code = (
            "def combine(first, second):\n"
            "    result = (\n"
            "        first\n"
            "        + second\n"
            "    )\n"
            "    return result  # done"
        )
        png = _render_code_png(
            code,
            font=font,
            margin=(80, 50),
            bg=(24, 26, 31),
            fg=(225, 230, 235),
        )

        res = extract_text_from_image(png)
        assert res["ok"] is True
        assert res["confidence"] is not None and res["confidence"] >= 0.75
        lines = res["text"].splitlines()
        assert len(lines) == 6
        assert lines[0].startswith("def combine(")
        assert lines[1].startswith("    result")
        assert lines[2].startswith("        first")
        assert lines[3].startswith("        + second")
        assert lines[4] == "    )"
        assert lines[5].startswith("    return result")
        assert "# done" in lines[5]

    @pytest.mark.parametrize("font_size", [14, 32])
    def test_scale_and_font_size_invariance(self, font_size: int) -> None:
        font = _require_real_tesseract_and_font("consola.ttf", font_size)
        code = (
            "def add_pos(a, b):\n"
            "    if a > 0:\n"
            "        return a + b\n"
            "    return b"
        )
        png = _render_code_png(code, font=font, margin=(45 + font_size, 35))

        res = extract_text_from_image(png)
        assert res["ok"] is True
        lines = res["text"].splitlines()
        assert len(lines) == 4
        assert not lines[0].startswith(" ")
        assert lines[1].startswith("    if ")
        assert lines[2].startswith("        return ")
        assert lines[3].startswith("    return ")

    def test_ambiguous_low_confidence_image_warns_without_inventing_indent(self) -> None:
        font = _require_real_tesseract_and_font("consola.ttf", 13)
        code = "def f(x):\n    if x:\n        return x"
        png = _render_code_png(code, font=font, margin=(30, 25), blur_radius=2.1)

        res = extract_text_from_image(png)
        assert res["ok"] is True
        if res["confidence"] is not None:
            assert res["confidence"] < 0.65
        assert "low ocr confidence" in res["notes"].lower() or "unavailable" in res["notes"].lower()
        assert "preserved python indentation" not in res["notes"].lower()
        if res["text"]:
            assert not any(line.startswith("    ") for line in res["text"].splitlines())

    def test_real_screenshot_flows_cleanly_through_input_router(self) -> None:
        from utils.input_router import InputType, route_input

        font = _require_real_tesseract_and_font("consola.ttf", 24)
        code = "def greet(name):\n    return name"
        png = _render_code_png(code, font=font, margin=(70, 40))

        routed = route_input(image_input=png)
        assert routed.input_type == InputType.IMAGE_UPLOAD
        lines = routed.normalized_text.splitlines()
        assert lines[0].startswith("def greet")
        assert lines[1].startswith("    return name")
        assert routed.confidence >= 0.70
