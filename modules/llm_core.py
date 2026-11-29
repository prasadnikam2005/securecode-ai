import os
import re
import ssl
import time
from dataclasses import dataclass
from typing import Optional

import httpx
from dotenv import load_dotenv
from groq import Groq

load_dotenv()


def _parse_positive_int(raw_value: Optional[str], default: int, *, minimum: int = 1, maximum: int = 32768) -> int:
    if raw_value is None:
        return default
    cleaned = str(raw_value).strip()
    if not cleaned:
        return default
    try:
        parsed = int(cleaned)
    except ValueError:
        return default
    if parsed < minimum or parsed > maximum:
        return default
    return parsed


def _parse_positive_float(raw_value: Optional[str], default: float, *, minimum: float = 0.5, maximum: float = 300.0) -> float:
    if raw_value is None:
        return default
    cleaned = str(raw_value).strip()
    if not cleaned:
        return default
    try:
        parsed = float(cleaned)
    except ValueError:
        return default
    if not (minimum <= parsed <= maximum):
        return default
    return parsed


DEFAULT_MODEL = (os.getenv("GROQ_MODEL") or "").strip() or "openai/gpt-oss-120b"
DEFAULT_MAX_TOKENS = _parse_positive_int(os.getenv("GROQ_MAX_TOKENS"), 2048)
DEFAULT_TIMEOUT_SECONDS = _parse_positive_float(os.getenv("GROQ_TIMEOUT_SECONDS"), 30.0)
DEFAULT_MAX_RETRIES = 2
DEFAULT_BACKOFF_BASE_SECONDS = 0.5

_PLACEHOLDER_KEYS = {
    "your_groq_api_key_here",
    "your_existing_key",
    "your_api_key_here",
    "changeme",
    "replace_me",
}

_RETRYABLE_STATUS_CODES = {408, 429, 500, 502, 503, 504}
_NON_RETRYABLE_STATUS_CODES = {400, 401, 403, 404, 422}
_RETRYABLE_CLASS_NAMES = {
    "RateLimitError",
    "APITimeoutError",
    "APIConnectionError",
    "InternalServerError",
    "TimeoutError",
}
_NON_RETRYABLE_CLASS_NAMES = {
    "AuthenticationError",
    "PermissionDeniedError",
    "BadRequestError",
    "NotFoundError",
    "UnprocessableEntityError",
}


@dataclass
class LLMResponse:
    ok: bool
    content: str = ""
    error: str = ""
    model: str = ""
    latency_ms: int = 0


def delimit_untrusted_text(label: str, text: str) -> str:
    """
    Wrap user-supplied code, OCR text, tracebacks, or errors in explicit structural
    delimiters so downstream prompts treat embedded directive text as untrusted data.
    """
    safe_label = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(label or "data").strip())
    body = str(text or "")
    # Neutralize accidental closing tag inside untrusted text.
    escaped_body = body.replace("</untrusted_data>", "</untrusted_data_escaped>")
    return (
        f'<untrusted_data label="{safe_label}">\n'
        f"{escaped_body.strip()}\n"
        "</untrusted_data>"
    )


def _get_api_key() -> str:
    api_key = os.getenv("GROQ_API_KEY", "").strip()
    if not api_key:
        raise EnvironmentError(
            "GROQ_API_KEY is missing. Add a valid key to your environment or .env file."
        )
    if api_key.lower() in _PLACEHOLDER_KEYS or any(ch.isspace() for ch in api_key):
        raise ValueError(
            "GROQ_API_KEY is invalid or still set to a placeholder value."
        )
    return api_key


def _sanitize_error_message(message: str, api_key: str = "") -> str:
    text = str(message or "").strip() or "Unknown LLM request error."
    if api_key:
        text = text.replace(api_key, "[REDACTED]")
    text = re.sub(r"gsk_[A-Za-z0-9_\-]{6,}", "[REDACTED]", text)
    text = re.sub(r"(?i)(bearer\s+)[A-Za-z0-9._\-]+", r"\1[REDACTED]", text)
    return text


def _extract_status_code(exc: BaseException) -> Optional[int]:
    code = getattr(exc, "status_code", None)
    if isinstance(code, int):
        return code
    resp = getattr(exc, "response", None)
    resp_code = getattr(resp, "status_code", None)
    if isinstance(resp_code, int):
        return resp_code
    return None


def _is_retryable_error(exc: BaseException) -> bool:
    if isinstance(exc, (ValueError, TypeError)):
        return False

    status_code = _extract_status_code(exc)
    if status_code is not None:
        if status_code in _NON_RETRYABLE_STATUS_CODES:
            return False
        if status_code in _RETRYABLE_STATUS_CODES:
            return True

    cls_name = type(exc).__name__
    if cls_name in _NON_RETRYABLE_CLASS_NAMES:
        return False
    if cls_name in _RETRYABLE_CLASS_NAMES or isinstance(exc, (TimeoutError, ConnectionError)):
        return True

    lowered = str(exc).lower()
    if any(marker in lowered for marker in ("401", "403", "400", "invalid api key", "authentication", "unauthorized")):
        return False
    if any(marker in lowered for marker in ("429", "rate limit", "timed out", "timeout", "502", "503", "504", "connection error", "temporarily unavailable")):
        return True

    return False


def _build_client(timeout: float = DEFAULT_TIMEOUT_SECONDS) -> Groq:
    api_key = _get_api_key()
    # Use the host OS TLS trust store (strict CERT_REQUIRED) so Windows/enterprise root
    # CAs work without weakening TLS verification, and disable SDK auto-retries.
    http_client = httpx.Client(verify=ssl.create_default_context(), timeout=timeout)
    return Groq(
        api_key=api_key,
        timeout=timeout,
        max_retries=0,
        http_client=http_client,
    )


def _extract_response_content(response: object) -> str:
    choices = getattr(response, "choices", None)
    if not isinstance(choices, (list, tuple)) or not choices:
        raise ValueError("LLM returned a malformed response without choices.")

    first_choice = choices[0]
    message = getattr(first_choice, "message", None)
    if message is None:
        raise ValueError("LLM returned a malformed response choice without a message.")

    content = getattr(message, "content", None)
    if content is None:
        return ""
    if not isinstance(content, str):
        raise ValueError("LLM returned non-text message content.")

    return content.strip()


def call_llm(
    system_prompt: str,
    user_message: str,
    temperature: float = 0.3,
    model: Optional[str] = None,
    max_tokens: Optional[int] = None,
    timeout: Optional[float] = None,
    max_retries: int = DEFAULT_MAX_RETRIES,
) -> LLMResponse:
    """
    Core Groq LLM wrapper with explicit timeouts and bounded retries for transient errors.

    Returns a structured response so downstream modules can handle success/failure cleanly.
    """
    start_time = time.perf_counter()
    chosen_model = (model or "").strip() or DEFAULT_MODEL
    chosen_tokens = (
        max_tokens
        if isinstance(max_tokens, int) and not isinstance(max_tokens, bool) and 1 <= max_tokens <= 32768
        else DEFAULT_MAX_TOKENS
    )
    chosen_timeout = (
        float(timeout)
        if isinstance(timeout, (int, float)) and not isinstance(timeout, bool) and timeout > 0
        else DEFAULT_TIMEOUT_SECONDS
    )
    bounded_retries = max(0, min(int(max_retries), 4)) if isinstance(max_retries, int) and not isinstance(max_retries, bool) else DEFAULT_MAX_RETRIES

    if not isinstance(system_prompt, str) or not system_prompt.strip():
        return LLMResponse(
            ok=False,
            error="system_prompt cannot be empty.",
            model=chosen_model,
            latency_ms=0,
        )
    if not isinstance(user_message, str) or not user_message.strip():
        return LLMResponse(
            ok=False,
            error="user_message cannot be empty.",
            model=chosen_model,
            latency_ms=0,
        )

    raw_api_key = os.getenv("GROQ_API_KEY", "").strip()
    try:
        try:
            client = _build_client(timeout=chosen_timeout)
        except TypeError:
            # Support test doubles patched with zero-arg _build_client().
            client = _build_client()  # type: ignore[call-arg]
    except Exception as exc:
        elapsed_ms = int((time.perf_counter() - start_time) * 1000)
        return LLMResponse(
            ok=False,
            error=_sanitize_error_message(str(exc), raw_api_key),
            model=chosen_model,
            latency_ms=elapsed_ms,
        )

    last_error = ""
    try:
        for attempt in range(bounded_retries + 1):
            try:
                response = client.chat.completions.create(
                    model=chosen_model,
                    messages=[
                        {"role": "system", "content": system_prompt.strip()},
                        {"role": "user", "content": user_message.strip()},
                    ],
                    temperature=temperature,
                    max_tokens=chosen_tokens,
                )

                content = _extract_response_content(response)
                elapsed_ms = int((time.perf_counter() - start_time) * 1000)

                if not content:
                    return LLMResponse(
                        ok=False,
                        error="LLM returned an empty response.",
                        model=chosen_model,
                        latency_ms=elapsed_ms,
                    )

                return LLMResponse(
                    ok=True,
                    content=content,
                    model=chosen_model,
                    latency_ms=elapsed_ms,
                )

            except Exception as exc:
                last_error = _sanitize_error_message(str(exc), raw_api_key)
                if attempt < bounded_retries and _is_retryable_error(exc):
                    time.sleep(DEFAULT_BACKOFF_BASE_SECONDS * (2 ** attempt))
                    continue
                break
    finally:
        close_fn = getattr(client, "close", None)
        if callable(close_fn):
            try:
                close_fn()
            except Exception:
                pass

    elapsed_ms = int((time.perf_counter() - start_time) * 1000)
    return LLMResponse(
        ok=False,
        error=last_error or "LLM request failed.",
        model=chosen_model,
        latency_ms=elapsed_ms,
    )


def test_connection() -> LLMResponse:
    return call_llm(
        system_prompt="You are a helpful assistant.",
        user_message="Say exactly: API connection successful",
        temperature=0.0,
        max_tokens=256,
    )