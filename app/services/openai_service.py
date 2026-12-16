import asyncio
import json
import logging
import os
import re
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, AsyncGenerator, Dict, Literal, Optional

import httpx
from openai import AsyncOpenAI

logger = logging.getLogger(__name__)

AIProvider = Literal["agentrouter", "google", "openai"]

_REQUEST_PROVIDER: ContextVar[Optional[str]] = ContextVar("llm_request_provider", default=None)
_REQUEST_MODEL: ContextVar[Optional[str]] = ContextVar("llm_request_model", default=None)

_DEFAULT_PROVIDER = "agentrouter"
_DEFAULT_AGENTROUTER_BASE_URL = "https://agentrouter.org/v1"
_DEFAULT_AGENTROUTER_MODEL = "deepseek-v4.1-flash"
_DEFAULT_GOOGLE_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
_DEFAULT_GOOGLE_FALLBACK_MODELS = ("gemini-3.5-flash-lite", "gemini-4-hydrogen")
_RETRY_STATUS_CODES = {408, 429, 500, 502, 503, 504}
_AGENTROUTER_IDENTITY_HEADERS = {
    "HTTP-Referer": "https://kilocode.ai",
    "X-Title": "Kilo Code",
    "User-Agent": "Kilo-Code/2.4.0",
    "X-KILOCODE-EDITORNAME": "Visual Studio Code 2.4.0",
}

DEFAULT_MODEL = os.getenv("OPENAI_JSON_MODEL", "gpt-5.6-luna")
DEFAULT_COMPLETION_MODEL = os.getenv("OPENAI_COMPLETION_MODEL", "gpt-5.6-luna")
DEFAULT_MAX_TOKENS = int(os.getenv("MAX_TOKENS", "32768"))

_openai_client: Optional[AsyncOpenAI] = None


def _retry_delay(attempt: int) -> float:
    return 0.5 * (2 ** attempt)


def _normalize_provider(value: Optional[str]) -> AIProvider:
    normalized = (value or os.getenv("DEFAULT_AI_PROVIDER", _DEFAULT_PROVIDER)).strip().lower()
    if normalized in {"agent-router", "agent_router"}:
        normalized = "agentrouter"
    if normalized in {"gemini", "google-gemini", "google_gemini"}:
        normalized = "google"
    if normalized not in {"agentrouter", "google", "openai"}:
        raise ValueError(f"Unsupported AI provider: {value}")
    return normalized  # type: ignore[return-value]


def _resolve_agentrouter_api_key() -> str:
    key = (
        os.getenv("AGENTROUTER_API_KEY")
        or os.getenv("AGENT_ROUTER_API_KEY")
        or os.getenv("AGENT_ROUTER_TOKEN")
    )
    if not key:
        raise RuntimeError(
            "AgentRouter API key is not configured. Set AGENTROUTER_API_KEY or AGENT_ROUTER_TOKEN."
        )
    return key


def _resolve_google_api_key() -> Optional[str]:
    key = os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY")
    return key.strip() if key and key.strip() else None


def _resolve_openai_api_key() -> str:
    key = os.getenv("OPENAI_API_KEY")
    if not key:
        raise RuntimeError("OpenAI API key is not configured. Set OPENAI_API_KEY.")
    return key


def _get_google_fallback_models() -> list[str]:
    raw = os.getenv("GOOGLE_FALLBACK_MODELS") or os.getenv("GOOGLE_MODEL")
    if raw:
        models = [item.strip() for item in raw.split(",") if item.strip()]
        if models:
            return models
    return list(_DEFAULT_GOOGLE_FALLBACK_MODELS)


def _resolve_model(provider: AIProvider, requested_model: Optional[str], *, json_mode: bool) -> str:
    if requested_model:
        return requested_model

    if provider == "agentrouter":
        return os.getenv("AGENTROUTER_MODEL", _DEFAULT_AGENTROUTER_MODEL)

    if provider == "google":
        return _get_google_fallback_models()[0]

    if json_mode:
        return os.getenv("OPENAI_JSON_MODEL", DEFAULT_MODEL)

    return os.getenv("OPENAI_COMPLETION_MODEL", DEFAULT_COMPLETION_MODEL)


def get_active_ai_settings(
    provider: Optional[str] = None,
    model: Optional[str] = None,
    *,
    json_mode: bool = False,
) -> tuple[AIProvider, str]:
    resolved_provider = _normalize_provider(provider or _REQUEST_PROVIDER.get())
    resolved_model = _resolve_model(resolved_provider, model or _REQUEST_MODEL.get(), json_mode=json_mode)
    return resolved_provider, resolved_model


def _get_fallback_targets(primary_provider: AIProvider, explicit_provider: Optional[str], explicit_model: Optional[str]) -> list[tuple[AIProvider, str]]:
    if explicit_provider or explicit_model or _REQUEST_PROVIDER.get() or _REQUEST_MODEL.get():
        return []

    if os.getenv("LLM_FALLBACK_ENABLED", "true").strip().lower() == "false":
        return []

    targets: list[tuple[AIProvider, str]] = []
    if primary_provider != "google" and _resolve_google_api_key():
        for model_name in _get_google_fallback_models():
            targets.append(("google", model_name))
    return targets


@contextmanager
def llm_request_context(provider: Optional[str] = None, model: Optional[str] = None):
    provider_token = _REQUEST_PROVIDER.set(provider)
    model_token = _REQUEST_MODEL.set(model)
    try:
        yield
    finally:
        _REQUEST_PROVIDER.reset(provider_token)
        _REQUEST_MODEL.reset(model_token)


def _get_openai_client() -> AsyncOpenAI:
    global _openai_client
    if _openai_client is None:
        _openai_client = AsyncOpenAI(api_key=_resolve_openai_api_key())
    return _openai_client


def _agentrouter_endpoint() -> str:
    return f"{os.getenv('AGENTROUTER_BASE_URL', _DEFAULT_AGENTROUTER_BASE_URL).rstrip('/')}/chat/completions"


def _google_endpoint() -> str:
    return f"{os.getenv('GOOGLE_BASE_URL', _DEFAULT_GOOGLE_BASE_URL).rstrip('/')}/chat/completions"


def _agentrouter_headers() -> dict[str, str]:
    return {
        **_AGENTROUTER_IDENTITY_HEADERS,
        "Content-Type": "application/json",
        "Authorization": f"Bearer {_resolve_agentrouter_api_key()}",
    }


def _google_headers() -> dict[str, str]:
    api_key = _resolve_google_api_key()
    if not api_key:
        raise RuntimeError("Google API key is not configured. Set GOOGLE_API_KEY or GEMINI_API_KEY.")
    return {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }


def _extract_error_message(payload: Any) -> str:
    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, dict):
            return str(error.get("message") or payload)
        if isinstance(error, list) and error and isinstance(error[0], dict):
            return str(error[0].get("error", {}).get("message") or error[0].get("message") or payload)
    return str(payload)


async def _post_openai_compatible(
    *,
    provider_label: str,
    endpoint: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    timeout_seconds: float,
) -> dict[str, Any]:
    last_error: Optional[Exception] = None

    async with httpx.AsyncClient(timeout=timeout_seconds) as client:
        for attempt in range(3):
            if attempt:
                await asyncio.sleep(_retry_delay(attempt - 1))
            try:
                response = await client.post(endpoint, headers=headers, json=payload)
            except httpx.TimeoutException as exc:
                last_error = exc
                continue
            except httpx.RequestError as exc:
                raise RuntimeError(f"{provider_label} connection error: {exc}") from exc

            if response.status_code in _RETRY_STATUS_CODES and attempt < 2:
                last_error = RuntimeError(f"{provider_label} temporary error: {response.status_code}")
                continue

            if response.status_code >= 400:
                try:
                    body = response.json()
                except ValueError:
                    body = response.text
                raise RuntimeError(
                    f"{provider_label} API error ({response.status_code}): {_extract_error_message(body)}"
                )

            return response.json()

    if isinstance(last_error, httpx.TimeoutException):
        raise RuntimeError(f"{provider_label} request timed out.") from last_error
    if last_error is not None:
        raise RuntimeError(f"{provider_label} request failed after retries: {last_error}") from last_error
    raise RuntimeError(f"{provider_label} request failed after retries.")


async def _post_agentrouter(payload: dict[str, Any]) -> dict[str, Any]:
    return await _post_openai_compatible(
        provider_label="AgentRouter",
        endpoint=_agentrouter_endpoint(),
        headers=_agentrouter_headers(),
        payload=payload,
        timeout_seconds=float(os.getenv("AGENTROUTER_TIMEOUT_SECONDS", "120")),
    )


async def _post_google(payload: dict[str, Any]) -> dict[str, Any]:
    return await _post_openai_compatible(
        provider_label="Google Gemini",
        endpoint=_google_endpoint(),
        headers=_google_headers(),
        payload=payload,
        timeout_seconds=float(os.getenv("GOOGLE_TIMEOUT_SECONDS", "90")),
    )


async def _stream_openai_compatible(
    *,
    provider_label: str,
    endpoint: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    timeout_seconds: float,
) -> AsyncGenerator[str, None]:
    async with httpx.AsyncClient(timeout=timeout_seconds) as client:
        async with client.stream("POST", endpoint, headers=headers, json=payload) as response:
            if response.status_code >= 400:
                try:
                    body = await response.aread()
                    parsed = json.loads(body)
                except Exception:
                    parsed = response.reason_phrase or f"Unknown {provider_label} error"
                raise RuntimeError(
                    f"{provider_label} API error ({response.status_code}): {_extract_error_message(parsed)}"
                )

            async for line in response.aiter_lines():
                clean_line = line.strip()
                if not clean_line.startswith("data:"):
                    continue
                data = clean_line[5:].strip()
                if data and data not in {"[DONE]", "null"}:
                    yield data


async def _stream_agentrouter(payload: dict[str, Any]) -> AsyncGenerator[str, None]:
    async for data in _stream_openai_compatible(
        provider_label="AgentRouter",
        endpoint=_agentrouter_endpoint(),
        headers=_agentrouter_headers(),
        payload=payload,
        timeout_seconds=float(os.getenv("AGENTROUTER_TIMEOUT_SECONDS", "120")),
    ):
        yield data


async def _stream_google(payload: dict[str, Any]) -> AsyncGenerator[str, None]:
    async for data in _stream_openai_compatible(
        provider_label="Google Gemini",
        endpoint=_google_endpoint(),
        headers=_google_headers(),
        payload=payload,
        timeout_seconds=float(os.getenv("GOOGLE_TIMEOUT_SECONDS", "90")),
    ):
        yield data


async def _create_openai_chat_completion(
    *,
    model: str,
    messages: list[dict[str, str]],
    max_tokens: int,
    temperature: float,
    response_format: Optional[dict[str, str]] = None,
):
    del temperature  # gpt-5.6-luna only supports default temperature
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "max_completion_tokens": max_tokens,
    }
    if response_format is not None:
        payload["response_format"] = response_format
    return await _get_openai_client().chat.completions.create(**payload)


async def _create_openai_chat_stream(
    *,
    model: str,
    messages: list[dict[str, str]],
    max_tokens: int,
    temperature: float,
):
    del temperature  # gpt-5.6-luna only supports default temperature
    return await _get_openai_client().chat.completions.create(
        model=model,
        messages=messages,
        max_completion_tokens=max_tokens,
        stream=True,
    )


def _clean_json_string(content: str) -> str:
    if not content:
        return ""
    content = content.strip()
    if content.startswith("```"):
        lines = content.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].startswith("```"):
            lines = lines[:-1]
        content = "\n".join(lines).strip()
    return content


def _extract_json_payload(content: str) -> Dict[str, Any]:
    candidates = [_clean_json_string(content), content.strip()]

    fenced_match = re.search(r"```(?:json)?\s*(.*?)\s*```", content, flags=re.IGNORECASE | re.DOTALL)
    if fenced_match:
        candidates.append(fenced_match.group(1).strip())

    decoder = json.JSONDecoder()
    for candidate in candidates:
        if not candidate:
            continue
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

        brace_index = candidate.find("{")
        if brace_index == -1:
            continue

        try:
            parsed, _ = decoder.raw_decode(candidate[brace_index:])
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            continue

    raise ValueError("Failed to parse JSON response.")


def _next_json_token_limit(current_limit: int) -> int:
    configured_limit = int(os.getenv("AGENTROUTER_JSON_MAX_TOKENS", "8192"))
    return min(max(current_limit + 800, int(current_limit * 1.5)), configured_limit)


def _build_messages(system_message: str, prompt: str) -> list[dict[str, str]]:
    return [
        {"role": "system", "content": system_message},
        {"role": "user", "content": prompt},
    ]


async def _run_completion_once(
    *,
    provider: AIProvider,
    model: str,
    messages: list[dict[str, str]],
    max_tokens: int,
    temperature: float,
) -> str:
    if provider == "openai":
        response = await _create_openai_chat_completion(
            model=model,
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
        )
        content = response.choices[0].message.content if response.choices else ""
        if not (content or "").strip():
            raise ValueError("OpenAI returned empty completion content.")
        return content or ""

    post_fn = _post_agentrouter if provider == "agentrouter" else _post_google
    response = await post_fn(
        {
            "model": model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": False,
        }
    )
    choices = response.get("choices") or []
    content = choices[0].get("message", {}).get("content", "") if choices else ""
    if not (content or "").strip():
        raise ValueError(f"{provider} returned empty completion content.")
    return content


async def _run_json_completion_once(
    *,
    provider: AIProvider,
    model: str,
    messages: list[dict[str, str]],
    max_tokens: int,
    temperature: float,
) -> Dict[str, Any]:
    if provider == "openai":
        response = await _create_openai_chat_completion(
            model=model,
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
            response_format={"type": "json_object"},
        )
        choice = response.choices[0] if response.choices else None
        content = choice.message.content if choice and choice.message else ""
        if not (content or "").strip():
            finish_reason = choice.finish_reason if choice else "unknown"
            raise ValueError(f"OpenAI returned empty response (finish_reason: {finish_reason})")
        return _extract_json_payload(content)

    post_fn = _post_agentrouter if provider == "agentrouter" else _post_google
    attempt_max_tokens = max_tokens

    while True:
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "max_tokens": attempt_max_tokens,
            "temperature": temperature,
            "stream": False,
        }
        if provider == "google":
            payload["response_format"] = {"type": "json_object"}

        response = await post_fn(payload)
        choices = response.get("choices") or []
        if not choices:
            raise ValueError(f"{provider} returned no choices.")
        choice = choices[0]
        content = choice.get("message", {}).get("content") or ""

        try:
            return _extract_json_payload(content)
        except ValueError:
            finish_reason = choice.get("finish_reason")
            if finish_reason not in {"max_tokens", "length"}:
                raise

            next_limit = _next_json_token_limit(attempt_max_tokens)
            if next_limit <= attempt_max_tokens:
                raise ValueError(
                    f"Failed to parse JSON response because {provider} truncated output at max_tokens={attempt_max_tokens}."
                )
            attempt_max_tokens = next_limit


async def _run_stream_once(
    *,
    provider: AIProvider,
    model: str,
    messages: list[dict[str, str]],
    max_tokens: int,
    temperature: float,
) -> AsyncGenerator[str, None]:
    if provider == "openai":
        stream = await _create_openai_chat_stream(
            model=model,
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
        )
        async for chunk in stream:
            content = chunk.choices[0].delta.content if chunk.choices else None
            if content:
                yield content
        return

    stream_fn = _stream_agentrouter if provider == "agentrouter" else _stream_google
    async for raw_chunk in stream_fn(
        {
            "model": model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": True,
        }
    ):
        try:
            payload = json.loads(raw_chunk)
        except json.JSONDecodeError:
            continue

        if not isinstance(payload, dict):
            continue

        choices = payload.get("choices") or []
        content = choices[0].get("delta", {}).get("content") if choices else None
        if content:
            yield content


async def generate_completion(
    prompt: str,
    system_message: str = "You are a helpful AI assistant for education.",
    max_tokens: int = DEFAULT_MAX_TOKENS,
    temperature: float = 0.7,
    model: Optional[str] = None,
    provider: Optional[str] = None,
) -> str:
    """Generate a completion using primary provider with optional Google Gemini fallback."""
    resolved_provider, resolved_model = get_active_ai_settings(provider, model, json_mode=False)
    messages = _build_messages(system_message, prompt)
    attempts: list[tuple[AIProvider, str]] = [(resolved_provider, resolved_model)]
    attempts.extend(_get_fallback_targets(resolved_provider, provider, model))

    errors: list[str] = []
    for idx, (target_provider, target_model) in enumerate(attempts):
        try:
            return await _run_completion_once(
                provider=target_provider,
                model=target_model,
                messages=messages,
                max_tokens=max_tokens,
                temperature=temperature,
            )
        except Exception as exc:
            err_msg = f"{target_provider} ({target_model}): {exc}"
            errors.append(err_msg)
            if idx + 1 < len(attempts):
                next_provider, next_model = attempts[idx + 1]
                logger.warning(
                    "LLM completion failed on %s; falling back to %s (%s)",
                    err_msg,
                    next_provider,
                    next_model,
                )

    raise RuntimeError(" ; ".join(errors))


async def generate_json_completion(
    prompt: str,
    system_message: str = "You are a helpful AI assistant. Always respond with valid JSON.",
    max_tokens: int = DEFAULT_MAX_TOKENS,
    temperature: float = 0.7,
    model: Optional[str] = None,
    provider: Optional[str] = None,
) -> Dict[str, Any]:
    """Generate a JSON completion using primary provider with optional Google Gemini fallback."""
    resolved_provider, resolved_model = get_active_ai_settings(provider, model, json_mode=True)
    messages = _build_messages(system_message, prompt)
    attempts: list[tuple[AIProvider, str]] = [(resolved_provider, resolved_model)]
    attempts.extend(_get_fallback_targets(resolved_provider, provider, model))

    errors: list[str] = []
    for idx, (target_provider, target_model) in enumerate(attempts):
        try:
            return await _run_json_completion_once(
                provider=target_provider,
                model=target_model,
                messages=messages,
                max_tokens=max_tokens,
                temperature=temperature,
            )
        except Exception as exc:
            err_msg = f"{target_provider} ({target_model}): {exc}"
            errors.append(err_msg)
            if idx + 1 < len(attempts):
                next_provider, next_model = attempts[idx + 1]
                logger.warning(
                    "LLM JSON completion failed on %s; falling back to %s (%s)",
                    err_msg,
                    next_provider,
                    next_model,
                )

    raise RuntimeError(" ; ".join(errors))


async def stream_completion(
    prompt: str,
    system_message: str = "You are a helpful AI assistant.",
    max_tokens: int = DEFAULT_MAX_TOKENS,
    temperature: float = 0.7,
    model: Optional[str] = None,
    provider: Optional[str] = None,
) -> AsyncGenerator[str, None]:
    """Stream completion chunks using primary provider with fallback before first chunk."""
    resolved_provider, resolved_model = get_active_ai_settings(provider, model, json_mode=False)
    messages = _build_messages(system_message, prompt)
    attempts: list[tuple[AIProvider, str]] = [(resolved_provider, resolved_model)]
    attempts.extend(_get_fallback_targets(resolved_provider, provider, model))

    errors: list[str] = []
    for idx, (target_provider, target_model) in enumerate(attempts):
        yielded_any = False
        try:
            async for chunk in _run_stream_once(
                provider=target_provider,
                model=target_model,
                messages=messages,
                max_tokens=max_tokens,
                temperature=temperature,
            ):
                yielded_any = True
                yield chunk
            return
        except Exception as exc:
            if yielded_any:
                raise RuntimeError(f"{target_provider} ({target_model}) stream interrupted: {exc}") from exc
            err_msg = f"{target_provider} ({target_model}): {exc}"
            errors.append(err_msg)
            if idx + 1 < len(attempts):
                next_provider, next_model = attempts[idx + 1]
                logger.warning(
                    "LLM stream failed before first chunk on %s; falling back to %s (%s)",
                    err_msg,
                    next_provider,
                    next_model,
                )

    raise RuntimeError(" ; ".join(errors))
