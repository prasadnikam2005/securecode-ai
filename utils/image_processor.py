from __future__ import annotations

import io
import os
import re
import statistics
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple, Union

from PIL import Image, ImageEnhance, ImageOps, UnidentifiedImageError


try:
    import pytesseract
except Exception:
    pytesseract = None


SUPPORTED_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff"}
SUPPORTED_IMAGE_FORMATS = {"PNG", "JPEG", "WEBP", "BMP", "TIFF"}
DEFAULT_OCR_CONFIG = "--oem 3 --psm 6 -c preserve_interword_spaces=1"
DARK_LUMINANCE_THRESHOLD = 128.0
MIN_UPSCALE_WIDTH = 1000
MIN_UPSCALE_HEIGHT = 500
TINY_IMAGE_WIDTH = 500
TINY_IMAGE_HEIGHT = 250
MAX_UPSCALED_SIDE = 3000
LOW_CONFIDENCE_THRESHOLD = 0.65
MAX_LINE_HEIGHT_RATIO = 2.4
_REQUIRED_POS_KEYS = (
    "text",
    "left",
    "top",
    "width",
    "height",
    "block_num",
    "par_num",
    "line_num",
    "conf",
)


@dataclass
class ImageExtractionResult:
    ok: bool
    text: str = ""
    error: str = ""
    notes: str = ""
    image_size: str = ""
    detected_language: str = "unknown"
    confidence: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ok": self.ok,
            "text": self.text,
            "error": self.error,
            "notes": self.notes,
            "image_size": self.image_size,
            "detected_language": self.detected_language,
            "confidence": self.confidence,
        }


def is_supported_image_filename(filename: str) -> bool:
    if not filename:
        return False
    _, ext = os.path.splitext(filename.lower())
    return ext in SUPPORTED_IMAGE_EXTENSIONS


def _validate_filename_extension(filename: str) -> None:
    if not filename:
        return
    _, ext = os.path.splitext(filename.lower())
    if ext and ext not in SUPPORTED_IMAGE_EXTENSIONS:
        raise ValueError(
            f"Unsupported image file extension '{ext}'. Supported extensions: "
            f"{', '.join(sorted(SUPPORTED_IMAGE_EXTENSIONS))}."
        )


def _rewind_stream_if_seekable(stream: Any) -> None:
    seekable = False
    if hasattr(stream, "seekable"):
        try:
            seekable = bool(stream.seekable())
        except Exception:
            seekable = False
    elif hasattr(stream, "seek"):
        seekable = True

    if seekable and hasattr(stream, "seek"):
        try:
            stream.seek(0)
        except (OSError, io.UnsupportedOperation, ValueError):
            pass


def _open_and_validate_bytes(raw_bytes: bytes) -> Image.Image:
    if not raw_bytes:
        raise ValueError("Uploaded image stream is empty.")

    try:
        with Image.open(io.BytesIO(raw_bytes)) as probe:
            fmt = (probe.format or "").upper()
            if fmt and fmt not in SUPPORTED_IMAGE_FORMATS:
                raise ValueError(
                    f"Unsupported image format '{fmt}'. Supported formats: "
                    f"{', '.join(sorted(SUPPORTED_IMAGE_FORMATS))}."
                )
            probe.verify()

        img = Image.open(io.BytesIO(raw_bytes))
        img.load()
    except ValueError:
        raise
    except (UnidentifiedImageError, OSError, SyntaxError, EOFError) as exc:
        raise ValueError(f"Corrupt or unsupported image file: {exc}") from exc

    if img.width <= 0 or img.height <= 0:
        raise ValueError("Image has invalid dimensions.")
    return img


def load_image(source: Union[str, os.PathLike[str], bytes, bytearray, io.BytesIO, Any]) -> Image.Image:
    """
    Load and validate an image from a path, bytes, BytesIO, or Streamlit UploadedFile-like object.
    Rewinds seekable streams before reading and handles non-seekable streams gracefully.
    """
    if isinstance(source, Image.Image):
        copied = source.copy()
        copied.load()
        if copied.width <= 0 or copied.height <= 0:
            raise ValueError("Image has invalid dimensions.")
        return copied

    if isinstance(source, (str, os.PathLike)):
        path_str = os.fspath(source)
        _validate_filename_extension(path_str)
        try:
            with open(path_str, "rb") as fh:
                raw_bytes = fh.read()
        except OSError as exc:
            raise ValueError(f"Unable to read image file '{path_str}': {exc}") from exc
        return _open_and_validate_bytes(raw_bytes)

    if isinstance(source, (bytes, bytearray)):
        return _open_and_validate_bytes(bytes(source))

    if hasattr(source, "read"):
        source_name = getattr(source, "name", "")
        if isinstance(source_name, str) and source_name:
            _validate_filename_extension(source_name)
        _rewind_stream_if_seekable(source)
        data = source.read()
        if not isinstance(data, (bytes, bytearray)):
            raise ValueError("Image stream must yield bytes.")
        return _open_and_validate_bytes(bytes(data))

    raise TypeError(f"Unsupported image source type: {type(source)}")


def _median_luminance(gray_image: Image.Image) -> float:
    histogram = gray_image.histogram()
    total = sum(histogram)
    if total <= 0:
        return 255.0
    midpoint = total / 2.0
    cumulative = 0
    for level, count in enumerate(histogram[:256]):
        cumulative += count
        if cumulative >= midpoint:
            return float(level)
    return 255.0


def _flatten_alpha_to_rgb(image: Image.Image) -> Image.Image:
    if image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info):
        rgba = image.convert("RGBA")
        background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        return Image.alpha_composite(background, rgba).convert("RGB")
    return image


def preprocess_image(image: Image.Image) -> Image.Image:
    """
    Luminance-aware preprocessing for OCR on light and dark code screenshots:
    - flatten alpha transparency safely
    - convert to grayscale
    - invert dark-background screenshots (median luminance < 128) so Tesseract sees dark text on light background
    - upscale small code screenshots with bicubic interpolation within safe bounds
    - apply gentle contrast normalization without degrading clean light-background screenshots
    """
    working = _flatten_alpha_to_rgb(image)
    gray = ImageOps.grayscale(working)

    is_dark_background = _median_luminance(gray) < DARK_LUMINANCE_THRESHOLD
    if is_dark_background:
        gray = ImageOps.invert(gray)

    scale = 1
    if gray.width < TINY_IMAGE_WIDTH or gray.height < TINY_IMAGE_HEIGHT:
        scale = 3
    elif gray.width < MIN_UPSCALE_WIDTH or gray.height < MIN_UPSCALE_HEIGHT:
        scale = 2

    if scale > 1:
        max_side = max(gray.width, gray.height)
        if max_side * scale > MAX_UPSCALED_SIDE:
            scale = max(1, MAX_UPSCALED_SIDE // max(1, max_side))

    if scale > 1:
        resampling = getattr(Image, "Resampling", Image)
        gray = gray.resize(
            (gray.width * scale, gray.height * scale),
            resample=resampling.BICUBIC,
        )

    if is_dark_background:
        gray = ImageOps.autocontrast(gray, cutoff=1)
        gray = ImageEnhance.Contrast(gray).enhance(1.35)
    else:
        extrema = gray.getextrema()
        if isinstance(extrema, tuple) and (extrema[1] - extrema[0]) < 200:
            gray = ImageOps.autocontrast(gray, cutoff=0)

    return gray


def clean_extracted_text(text: str) -> str:
    """
    Normalize OCR text while preserving code indentation and line breaks.
    """
    if not text:
        return ""

    text = text.replace("\x0c", "").replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("“", '"').replace("”", '"').replace("’", "'").replace("‘", "'")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)

    lines = [line.rstrip() for line in text.splitlines()]
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()

    return "\n".join(lines)


def looks_like_code(text: str) -> bool:
    """
    Simple heuristic to detect whether OCR output is probably code.
    """
    if not text:
        return False

    indicators = [
        "def ",
        "class ",
        "import ",
        "from ",
        "if __name__",
        "return ",
        "{",
        "}",
        "(",
        ")",
        "=",
        "print(",
    ]

    lower = text.lower()
    score = sum(1 for item in indicators if item in lower)
    return score >= 4


def _fetch_ocr_data(processed: Image.Image, ocr_config: str) -> Optional[Dict[str, Any]]:
    """Fetch pytesseract image_to_data dictionary when available, else None."""
    if pytesseract is None or not hasattr(pytesseract, "image_to_data"):
        return None

    output_ns = getattr(pytesseract, "Output", None)
    output_dict = getattr(output_ns, "DICT", None)
    if output_dict is None:
        return None

    try:
        data = pytesseract.image_to_data(processed, config=ocr_config, output_type=output_dict)
    except Exception:
        return None

    return data if isinstance(data, dict) else None


def _confidence_from_data(data: Optional[Dict[str, Any]]) -> Optional[float]:
    """Compute mean word confidence in [0.0, 1.0] from an image_to_data dictionary."""
    if not isinstance(data, dict):
        return None

    confs = data.get("conf", [])
    texts = data.get("text", [])
    valid_scores: List[float] = []

    for idx, raw_conf in enumerate(confs):
        if idx < len(texts) and not str(texts[idx]).strip():
            continue
        try:
            score = float(raw_conf)
        except (TypeError, ValueError):
            continue
        if score >= 0.0:
            valid_scores.append(min(score, 100.0))

    if not valid_scores:
        return None

    return round((sum(valid_scores) / len(valid_scores)) / 100.0, 4)


def _measure_ocr_confidence(processed: Image.Image, ocr_config: str) -> Optional[float]:
    """
    Compute mean word confidence in [0.0, 1.0] from pytesseract word data when available.
    Returns None instead of inventing a confidence value when unavailable.
    """
    return _confidence_from_data(_fetch_ocr_data(processed, ocr_config))


def _has_existing_indentation(text: str) -> bool:
    """Return True when OCR raw output already carries meaningful multi-level indentation."""
    indents: List[int] = []
    for line in (text or "").splitlines():
        if not line.strip():
            continue
        expanded = line.expandtabs(4)
        lead = len(expanded) - len(expanded.lstrip(" "))
        indents.append(lead)
    if not indents:
        return False
    return max(indents) >= 2 and len(set(indents)) >= 2


def _cluster_line_indents(
    lines: List[Tuple[int, int, float, List[Tuple[int, int, int, int, float, str]]]],
    char_width: float,
) -> Optional[Dict[int, int]]:
    """
    Cluster horizontal line start positions into column-aligned indentation space counts.
    Returns None if horizontal jitter/spread within a cluster is too inconsistent.
    """
    base_left = min(line[1] for line in lines)
    sorted_lefts = sorted(line[1] for line in lines)
    clusters: List[List[int]] = []

    for left_val in sorted_lefts:
        if not clusters or (left_val - statistics.mean(clusters[-1])) > 0.7 * char_width:
            clusters.append([left_val])
        else:
            clusters[-1].append(left_val)

    for cl in clusters:
        if (max(cl) - min(cl)) > 1.15 * char_width:
            return None

    cluster_offsets = [
        max(0.0, (statistics.mean(cl) - base_left) / char_width)
        for cl in clusters
    ]
    positive_offsets = [off for off in cluster_offsets if off >= 0.7]
    uses_four_space_grid = bool(positive_offsets) and all(
        abs(off - (4 * round(off / 4))) <= 0.48 for off in positive_offsets
    )

    indent_by_left: Dict[int, int] = {}
    for cl, off in zip(clusters, cluster_offsets):
        if off < 0.7:
            spaces = 0
        elif uses_four_space_grid:
            spaces = max(4, int(4 * round(off / 4)))
        else:
            spaces = max(1, int(round(off)))
        for left_val in cl:
            indent_by_left[left_val] = spaces
    return indent_by_left


def _join_line_words(
    words: List[Tuple[int, int, int, int, float, str]],
    char_width: float,
) -> str:
    """Reconstruct a single OCR text line from left-sorted word boxes."""
    parts = [words[0][5]]
    for idx in range(1, len(words)):
        prev_w = words[idx - 1]
        cur_w = words[idx]
        gap = cur_w[0] - (prev_w[0] + prev_w[2])
        if gap <= 0.12 * char_width and (
            cur_w[5][:1] in ":,.])}" or prev_w[5][-1:] in "([{."
        ):
            parts.append(cur_w[5])
        elif gap >= 1.8 * char_width:
            space_count = max(2, min(8, int(round(gap / char_width))))
            parts.append((" " * space_count) + cur_w[5])
        else:
            parts.append(" " + cur_w[5])
    return "".join(parts)


def _reconstruct_code_with_indentation(
    data: Optional[Dict[str, Any]],
    raw_text: str,
    confidence: Optional[float],
) -> Dict[str, Any]:
    """
    Reconstruct Python line breaks and indentation from `image_to_data` word coordinates
    when positional evidence and OCR confidence are reliable. Preserves existing OCR
    indentation or falls back to raw OCR text with an explicit formatting warning.
    """
    if not raw_text:
        return {"text": "", "reconstructed": False, "warning": ""}

    if _has_existing_indentation(raw_text):
        return {"text": raw_text, "reconstructed": False, "warning": ""}

    if not isinstance(data, dict) or not all(k in data for k in _REQUIRED_POS_KEYS):
        return {"text": raw_text, "reconstructed": False, "warning": ""}

    row_count = min(len(data[k]) for k in _REQUIRED_POS_KEYS)
    if row_count == 0:
        return {"text": raw_text, "reconstructed": False, "warning": ""}

    grouped: Dict[Tuple[int, int, int], List[Tuple[int, int, int, int, float, str]]] = {}
    levels = data.get("level")
    for idx in range(row_count):
        if levels is not None and idx < len(levels):
            try:
                if int(levels[idx]) != 5:
                    continue
            except (TypeError, ValueError):
                pass
        word_text = str(data["text"][idx])
        if not word_text.strip():
            continue
        try:
            left = int(data["left"][idx])
            top = int(data["top"][idx])
            width = int(data["width"][idx])
            height = int(data["height"][idx])
            word_conf = float(data["conf"][idx])
            line_key = (
                int(data["block_num"][idx]),
                int(data["par_num"][idx]),
                int(data["line_num"][idx]),
            )
        except (TypeError, ValueError):
            continue
        if width <= 0 or height <= 0 or left < 0 or top < 0:
            continue
        grouped.setdefault(line_key, []).append(
            (left, top, width, height, word_conf, word_text)
        )

    if not grouped:
        return {"text": raw_text, "reconstructed": False, "warning": ""}

    lines: List[Tuple[int, int, float, List[Tuple[int, int, int, int, float, str]]]] = []
    for ws in grouped.values():
        ws.sort(key=lambda item: (item[0], item[0] + item[2]))
        lines.append(
            (min(w[1] for w in ws), ws[0][0], float(statistics.median(w[3] for w in ws)), ws)
        )
    lines.sort(key=lambda item: (item[0], item[1]))

    if len(lines) <= 1:
        return {"text": raw_text, "reconstructed": False, "warning": ""}

    line_heights = [line[2] for line in lines if line[2] > 0]
    if (
        len(line_heights) >= 2
        and (max(line_heights) / max(1.0, min(line_heights))) > MAX_LINE_HEIGHT_RATIO
    ):
        return {
            "text": raw_text,
            "reconstructed": False,
            "warning": "Positional indentation could not be reconstructed reliably due to inconsistent line heights; verify code indentation manually.",
        }

    pitches: List[float] = []
    box_widths: List[float] = []
    for _, _, l_height, ws in lines:
        for i, cur_w in enumerate(ws):
            token_len = len(cur_w[5])
            if token_len >= 3:
                box_widths.append(cur_w[2] / token_len)
            if i + 1 < len(ws) and 1 <= token_len <= 20:
                nxt_w = ws[i + 1]
                gap = nxt_w[0] - (cur_w[0] + cur_w[2])
                if 0.15 * l_height <= gap <= 1.5 * l_height:
                    pitches.append((nxt_w[0] - cur_w[0]) / (token_len + 1))

    if len(pitches) >= 2:
        char_width = float(statistics.median(pitches))
    elif pitches or box_widths:
        char_width = float(statistics.median(pitches + box_widths))
    else:
        char_width = 0.55 * float(statistics.median(line_heights))

    if char_width < 3.0:
        return {
            "text": raw_text,
            "reconstructed": False,
            "warning": "Positional indentation could not be reconstructed reliably from character widths; verify code indentation manually.",
        }

    if confidence is None or confidence < LOW_CONFIDENCE_THRESHOLD:
        return {
            "text": raw_text,
            "reconstructed": False,
            "warning": "Positional indentation could not be reconstructed confidently due to low OCR confidence; verify indentation manually.",
        }

    indent_by_left = _cluster_line_indents(lines, char_width)
    if indent_by_left is None:
        return {
            "text": raw_text,
            "reconstructed": False,
            "warning": "Positional indentation could not be reconstructed confidently due to irregular horizontal alignment; verify indentation manually.",
        }

    deltas = [
        lines[i][0] - lines[i - 1][0]
        for i in range(1, len(lines))
        if lines[i][0] > lines[i - 1][0]
    ]
    tight_step = 0.0
    if deltas:
        tight_candidates = [d for d in deltas if d <= 1.45 * min(deltas)]
        tight_step = float(statistics.median(tight_candidates or deltas))
    median_height = float(statistics.median(line_heights))

    out_lines: List[str] = []
    for idx, (l_top, l_left, _l_height, ws) in enumerate(lines):
        if idx > 0:
            dy = l_top - lines[idx - 1][0]
            has_blank_gap = (
                (len(deltas) >= 2 and tight_step > 0 and dy >= 1.65 * tight_step)
                or (len(deltas) == 1 and median_height > 0 and dy >= 2.75 * median_height)
            )
            if has_blank_gap:
                out_lines.append("")
        spaces = indent_by_left.get(l_left, 0)
        out_lines.append((" " * spaces) + _join_line_words(ws, char_width))

    reconstructed_text = clean_extracted_text("\n".join(out_lines))
    if not reconstructed_text:
        return {
            "text": raw_text,
            "reconstructed": False,
            "warning": "Positional indentation reconstruction yielded empty text; reverted to raw OCR output.",
        }
    return {"text": reconstructed_text, "reconstructed": True, "warning": ""}


def _is_tesseract_not_found_error(exc: Exception) -> bool:
    if isinstance(exc, FileNotFoundError):
        return True
    tnf_cls = getattr(pytesseract, "TesseractNotFoundError", None) if pytesseract is not None else None
    if isinstance(tnf_cls, type) and issubclass(tnf_cls, BaseException) and isinstance(exc, tnf_cls):
        return True
    msg = str(exc).lower()
    return "tesseract is not installed" in msg or "tesseract_cmd" in msg


def extract_text_from_image(source: Union[str, bytes, bytearray, io.BytesIO, Any]) -> Dict[str, Any]:
    """
    Extract text from an image using OCR.

    Returns a structured dict so the app can display errors cleanly.
    """
    if pytesseract is None:
        return ImageExtractionResult(
            ok=False,
            text="",
            error=(
                "pytesseract is not installed. Install pytesseract and Tesseract OCR "
                "to enable image extraction."
            ),
            notes="OCR unavailable.",
            image_size="",
            detected_language="unknown",
            confidence=None,
        ).to_dict()

    try:
        image = load_image(source)
        image_size = f"{image.width}x{image.height}"

        processed = preprocess_image(image)
        raw_text = pytesseract.image_to_string(processed, config=DEFAULT_OCR_CONFIG)
        cleaned_raw = clean_extracted_text(raw_text)
        ocr_data = _fetch_ocr_data(processed, DEFAULT_OCR_CONFIG) if cleaned_raw else None
        confidence = _confidence_from_data(ocr_data) if cleaned_raw else None
        recon = _reconstruct_code_with_indentation(ocr_data, cleaned_raw, confidence)
        cleaned_text = recon["text"]

        notes: List[str] = []
        if not cleaned_text:
            notes.append("OCR returned empty text.")
        else:
            if looks_like_code(cleaned_text):
                notes.append("Extracted text looks code-like.")
            else:
                notes.append("Extracted text looks more like prose than code.")

            if recon["reconstructed"]:
                notes.append("Preserved Python indentation from OCR word positions.")
            elif recon["warning"]:
                notes.append(recon["warning"])

            if confidence is not None and confidence < LOW_CONFIDENCE_THRESHOLD:
                notes.append(
                    f"Low OCR confidence ({confidence:.0%}); verify indentation and symbols carefully."
                )
            elif confidence is None:
                notes.append("OCR confidence unavailable; verify extracted characters and indentation.")
            else:
                notes.append("OCR extraction is best-effort; review extracted code before running.")

        return ImageExtractionResult(
            ok=True,
            text=cleaned_text,
            error="",
            notes=" ".join(notes),
            image_size=image_size,
            detected_language="unknown",
            confidence=confidence,
        ).to_dict()

    except Exception as exc:
        if _is_tesseract_not_found_error(exc):
            err_msg = (
                "Tesseract OCR executable not found. Install Tesseract OCR and ensure it is "
                "on PATH or configured via pytesseract.pytesseract.tesseract_cmd."
            )
            note_msg = "Tesseract OCR executable unavailable."
        else:
            err_msg = str(exc)
            note_msg = "Image extraction failed."

        return ImageExtractionResult(
            ok=False,
            text="",
            error=err_msg,
            notes=note_msg,
            image_size="",
            detected_language="unknown",
            confidence=None,
        ).to_dict()


def image_to_code_candidate(source: Union[str, bytes, bytearray, io.BytesIO, Any]) -> Dict[str, Any]:
    """
    Extract text and return a code-focused payload for the input router.
    """
    result = extract_text_from_image(source)

    if not result.get("ok"):
        return result

    text = result.get("text", "")
    if not text.strip():
        result["notes"] = (result.get("notes", "") + " No usable text found.").strip()
        return result

    return result