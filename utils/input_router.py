from __future__ import annotations

import ast
import re
from dataclasses import dataclass, asdict
from enum import Enum
from typing import Any, Dict, Optional

from utils.image_processor import image_to_code_candidate


class InputType(str, Enum):
    TEXT_PROMPT = "text_prompt"
    CODE_INPUT = "code_input"
    IMAGE_UPLOAD = "image_upload"
    EMPTY = "empty"
    UNKNOWN = "unknown"


@dataclass
class RoutedInput:
    input_type: InputType
    raw_text: str = ""
    normalized_text: str = ""
    confidence: float = 0.0
    notes: str = ""
    image_result: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["input_type"] = self.input_type.value
        return data


_PROMPT_LEAD_VERBS = (
    "write",
    "create",
    "build",
    "make",
    "implement",
    "generate",
    "explain",
    "describe",
    "what",
    "why",
    "how",
    "fix",
    "debug",
    "refactor",
    "optimize",
    "convert",
    "compare",
    "show",
    "help",
    "tell",
    "can",
    "could",
    "please",
    "list",
    "find",
    "design",
    "check",
    "review",
    "test",
    "summarize",
    "translate",
)

_PROSE_WORDS = {
    "a",
    "an",
    "the",
    "and",
    "or",
    "between",
    "about",
    "using",
    "with",
    "without",
    "for",
    "from",
    "into",
    "explain",
    "write",
    "create",
    "build",
    "function",
    "program",
    "script",
    "example",
    "difference",
    "work",
    "works",
    "how",
    "why",
    "what",
    "please",
}

_STRUCTURAL_AST_NODES = (
    ast.FunctionDef,
    ast.AsyncFunctionDef,
    ast.ClassDef,
    ast.Import,
    ast.ImportFrom,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.With,
    ast.AsyncWith,
    ast.Try,
    ast.If,
    ast.Return,
    ast.Raise,
    ast.Assign,
    ast.AnnAssign,
    ast.AugAssign,
)


def _clean_text(text: str) -> str:
    if not text:
        return ""
    return text.strip()


def _clean_code_preserving_indent(text: str) -> str:
    if not text or not text.strip():
        return ""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").splitlines()
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(line.rstrip() for line in lines)


def _has_prompt_framing(text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return False
    first_line = stripped.splitlines()[0].strip().lower()
    words = re.findall(r"[a-z]+", first_line)
    if not words:
        return False
    if words[0] in _PROMPT_LEAD_VERBS and not first_line.startswith(("from ", "import ", "def ", "class ")):
        return True
    # Unindented sentence-like phrasing containing several English prose connectors
    if len(stripped.splitlines()) == 1 and sum(1 for w in words if w in _PROSE_WORDS) >= 2:
        return True
    return False


def _is_valid_python_code_ast(text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return False
    try:
        tree = ast.parse(stripped)
    except SyntaxError:
        return False

    if not tree.body:
        return False

    has_structural = any(isinstance(node, _STRUCTURAL_AST_NODES) for node in tree.body)
    return has_structural or len(tree.body) >= 2


def _code_signal_score(text: str) -> int:
    stripped = text.strip()
    if not stripped:
        return 0

    lines = [line for line in stripped.splitlines() if line.strip()]
    if not lines:
        return 0

    score = 0

    if _is_valid_python_code_ast(stripped):
        score += 3

    line_start_patterns = (
        r"^\s*(?:async\s+)?def\s+[A-Za-z_]\w*\s*\(",
        r"^\s*class\s+[A-Za-z_]\w*(?:\s*\(.*\))?\s*:",
        r"^\s*import\s+[A-Za-z_]\w*",
        r"^\s*from\s+[A-Za-z_\.]+\s+import\s+",
        r"^\s*if\s+__name__\s*==\s*['\"]__main__['\"]\s*:",
        r"^\s*@\w+",
        r"^\s*(?:try|else|finally)\s*:",
        r"^\s*except(?:\s+[^:]+)?\s*:",
        r"^\s*(?:function\s+\w+|public\s+static\s+void\s+main|const\s+\w+\s*=|let\s+\w+\s*=)",
    )
    matched_structural_lines = sum(
        1 for line in lines if any(re.match(pat, line) for pat in line_start_patterns)
    )
    if matched_structural_lines >= 2:
        score += 3
    elif matched_structural_lines == 1:
        score += 1

    if any(line.startswith(("    ", "\t")) for line in lines):
        score += 2
    if any(token in stripped for token in ("{\n", "}\n", ";\n", "=>", "console.log(")):
        score += 2
    if stripped.count("(") + stripped.count(")") >= 4 and len(lines) >= 2:
        score += 1
    if sum(1 for line in lines if re.match(r"^\s*[A-Za-z_]\w*\s*=\s*.+$", line)) >= 2:
        score += 1

    return score


def _looks_like_code(text: str) -> bool:
    if not text:
        return False

    stripped = text.strip()
    if not stripped:
        return False

    score = _code_signal_score(stripped)
    if _has_prompt_framing(stripped):
        # Mixed natural-language + code should only count as pure code if it clearly
        # isn't wrapped in prompt prose; e.g. valid multi-line code after zero prose.
        return False

    return score >= 3


def _looks_like_natural_language(text: str) -> bool:
    if not text:
        return False

    stripped = text.strip()
    if not stripped:
        return False

    if not any(ch.isalnum() for ch in stripped):
        return False

    return not _looks_like_code(stripped)


def route_input(
    text_prompt: str = "",
    code_input: str = "",
    image_input: Any = None,
) -> RoutedInput:
    """
    Route the user input into one of the supported modes:
    - text prompt
    - pasted code
    - image upload

    Priority:
    1. code_input if provided (respecting explicit pasted-code UI intent)
    2. image_input if provided
    3. text_prompt (natural-language prompts, mixed prompts, or standalone code)
    """
    raw_code_input = code_input
    text_prompt = _clean_text(text_prompt)
    code_input = _clean_text(code_input)

    # 1) Prefer explicit code input if present
    if code_input:
        preserved_code = _clean_code_preserving_indent(raw_code_input) or code_input
        if _looks_like_code(preserved_code) or _code_signal_score(preserved_code) >= 2:
            return RoutedInput(
                input_type=InputType.CODE_INPUT,
                raw_text=preserved_code,
                normalized_text=preserved_code,
                confidence=0.95,
                notes="Detected pasted code input.",
            )
        # If user pasted text into code box but it does not look like code,
        # still treat it as code input because UI intent matters.
        return RoutedInput(
            input_type=InputType.CODE_INPUT,
            raw_text=preserved_code,
            normalized_text=preserved_code,
            confidence=0.75,
            notes="Received text in code input area; treated as code input by UI intent.",
        )

    # 2) Image input
    if image_input is not None:
        image_result = image_to_code_candidate(image_input)

        if image_result.get("ok"):
            extracted = _clean_code_preserving_indent(image_result.get("text", ""))
            raw_conf = image_result.get("confidence")
            if isinstance(raw_conf, (int, float)):
                routed_conf = max(0.0, min(1.0, float(raw_conf)))
            else:
                routed_conf = 0.85 if extracted else 0.5
            return RoutedInput(
                input_type=InputType.IMAGE_UPLOAD,
                raw_text="",
                normalized_text=extracted,
                confidence=routed_conf,
                notes=image_result.get("notes", "Image processed successfully."),
                image_result=image_result,
            )

        return RoutedInput(
            input_type=InputType.IMAGE_UPLOAD,
            raw_text="",
            normalized_text="",
            confidence=0.0,
            notes=image_result.get("error", "Image extraction failed."),
            image_result=image_result,
        )

    # 3) Text prompt
    if text_prompt:
        if _looks_like_code(text_prompt):
            preserved = _clean_code_preserving_indent(text_prompt)
            return RoutedInput(
                input_type=InputType.CODE_INPUT,
                raw_text=preserved,
                normalized_text=preserved,
                confidence=0.85,
                notes="Detected source code submitted in text prompt input.",
            )

        if _looks_like_natural_language(text_prompt):
            code_signals = _code_signal_score(text_prompt)
            words = re.findall(r"[A-Za-z0-9_+#]+", text_prompt)
            if code_signals >= 2:
                return RoutedInput(
                    input_type=InputType.TEXT_PROMPT,
                    raw_text=text_prompt,
                    normalized_text=text_prompt,
                    confidence=0.70,
                    notes="Detected natural language prompt containing inline code or technical keywords.",
                )
            if len(text_prompt) < 10 or len(words) == 1:
                return RoutedInput(
                    input_type=InputType.TEXT_PROMPT,
                    raw_text=text_prompt,
                    normalized_text=text_prompt,
                    confidence=0.80,
                    notes="Detected concise natural language prompt.",
                )
            return RoutedInput(
                input_type=InputType.TEXT_PROMPT,
                raw_text=text_prompt,
                normalized_text=text_prompt,
                confidence=0.90,
                notes="Detected natural language prompt.",
            )

        return RoutedInput(
            input_type=InputType.UNKNOWN,
            raw_text=text_prompt,
            normalized_text=text_prompt,
            confidence=0.35,
            notes="Input lacks alphanumeric prompt or code content.",
        )

    # 4) Empty
    return RoutedInput(
        input_type=InputType.EMPTY,
        raw_text="",
        normalized_text="",
        confidence=1.0,
        notes="No input provided.",
    )


def route_input_dict(
    text_prompt: str = "",
    code_input: str = "",
    image_input: Any = None,
) -> Dict[str, Any]:
    """
    Dict-friendly wrapper for Streamlit and pipeline usage.
    """
    return route_input(
        text_prompt=text_prompt,
        code_input=code_input,
        image_input=image_input,
    ).to_dict()