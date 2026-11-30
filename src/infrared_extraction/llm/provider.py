from __future__ import annotations

import json
import base64
import hashlib
import mimetypes
import time
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from openai import OpenAI

from infrared_extraction.tracing import record_call


_SYSTEM_MESSAGE = "请严格遵守下方抽取协议，只返回一个合法JSON对象。Follow the supplied extraction protocol and return one valid JSON object only."


@dataclass(frozen=True)
class GenerationRequest:
    prompt: str
    response_schema: dict[str, Any]
    metadata: dict[str, Any]
    image_paths: tuple[Path, ...] = ()
    image_contexts: tuple[str, ...] = ()


@dataclass(frozen=True)
class GenerationResponse:
    raw_text: str
    parsed_json: dict[str, Any] | None
    provider: str
    model: str
    usage: dict[str, int | float | None] = field(default_factory=dict)


class LLMProvider(ABC):
    max_concurrency: int | None = None
    @abstractmethod
    def generate_json(self, request: GenerationRequest) -> GenerationResponse:
        """Return raw model text and parsed JSON when parsing succeeded."""


def parse_json_object(raw: str) -> tuple[dict[str, Any], list[str]]:
    """Shared parser for model responses, including wrapped/fenced JSON objects."""
    try:
        parsed = json.loads(raw)
        return parsed, [] if isinstance(parsed, dict) else ["json_value_was_not_an_object"]
    except json.JSONDecodeError as strict_error:
        try:
            parsed = json.loads(raw, strict=False)
            repairs = ["parsed_response_with_strict_false_due_to_control_character"]
            if not isinstance(parsed, dict):
                raise ValueError("Model JSON response must be an object")
            return parsed, repairs
        except (json.JSONDecodeError, ValueError):
            # Compatible endpoints occasionally append a second JSON object,
            # Markdown fences, or a short explanation after the first object.
            # Keep the first complete object and audit the representation fix;
            # semantic/schema validation remains the next gate.
            decoder = json.JSONDecoder(strict=False)
            for index, char in enumerate(raw):
                if char != "{":
                    continue
                try:
                    parsed, end = decoder.raw_decode(raw[index:])
                except json.JSONDecodeError:
                    continue
                if isinstance(parsed, dict):
                    repairs = ["extracted_first_json_object_from_wrapped_or_extra_text"]
                    if raw[:index].strip():
                        repairs.append("discarded_text_before_first_json_object")
                    if raw[index + end:].strip():
                        repairs.append("discarded_text_after_first_json_object")
                    return parsed, repairs
            raise strict_error


class ReplayProvider(LLMProvider):
    """Replay reviewed/saved responses by stage key; never calls an external model."""

    def __init__(self, responses: dict[str, Path | dict[str, Any]], model: str = "saved-response") -> None:
        self.responses = responses
        self.model = model
        self.calls: list[str] = []

    def generate_json(self, request: GenerationRequest) -> GenerationResponse:
        key = str(request.metadata["response_key"])
        start, timer = time.time(), time.perf_counter()
        call_id = request.metadata.get("call_id") or uuid.uuid4().hex
        raw, error = None, None
        try:
            if key not in self.responses:
                raise KeyError(f"Replay response not configured for {key}")
            source = self.responses[key]
            if isinstance(source, Path):
                raw = source.read_text(encoding="utf-8")
                data = json.loads(raw)
            else:
                data = source
                raw = json.dumps(data, ensure_ascii=False)
        except Exception as exc:
            error = exc
            raise
        finally:
            record_call(request, call_id=call_id, kind="replay", provider="replay", requested_model=self.model,
                        model=self.model, started_at=start, duration_ms=(time.perf_counter()-timer)*1000,
                        raw=raw, usage={}, error=error)
        self.calls.append(key)
        return GenerationResponse(raw, data, "replay", self.model, {})


class SequenceProvider(LLMProvider):
    """Return a configured sequence; useful for retry and failure-path tests."""

    def __init__(self, responses: list[GenerationResponse]) -> None:
        self.max_concurrency = 1
        self.responses = list(responses)
        self.calls = 0

    def generate_json(self, request: GenerationRequest) -> GenerationResponse:
        if not self.responses:
            raise RuntimeError("SequenceProvider has no response left")
        self.calls += 1
        return self.responses.pop(0)


class OpenAICompatibleProvider(LLMProvider):
    """JSON-mode provider for OpenAI-compatible Chat Completions endpoints."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str,
        timeout_seconds: float = 180.0,
        max_tokens: int = 32768,
        thinking: bool = False,
        reasoning_effort: str | None = None,
        image_detail: str | None = None,
        extra_body: dict[str, Any] | None = None,
        provider_name: str = "openai-compatible",
        max_concurrency: int | None = None,
        max_retries: int = 2,
        retry_backoff_seconds: float = 1.0,
        cache_dir: Path | None = None,
        use_json_schema: bool = False,
        json_mode: bool = True,
        client: Any | None = None,
    ) -> None:
        if not api_key:
            raise ValueError("API key must not be empty")
        self.model = model
        self.max_tokens = max_tokens
        self.thinking = thinking
        self.reasoning_effort = reasoning_effort
        self.image_detail = image_detail
        self.extra_body = dict(extra_body) if extra_body is not None else {
            "thinking": {"type": "enabled" if thinking else "disabled"}
        }
        self.provider_name = provider_name
        self.max_concurrency = max_concurrency
        self.max_retries = max(0, max_retries)
        self.retry_backoff_seconds = max(0.0, retry_backoff_seconds)
        self.cache_dir = Path(cache_dir).resolve() if cache_dir else None
        self.use_json_schema = use_json_schema
        self.json_mode = json_mode
        self.client = client or OpenAI(api_key=api_key, base_url=base_url, timeout=timeout_seconds, max_retries=0)

    def _cache_path(self, request: GenerationRequest) -> Path | None:
        if self.cache_dir is None:
            return None
        image_keys = []
        for image_path in request.image_paths:
            path = Path(image_path).resolve()
            stat = path.stat() if path.is_file() else None
            image_keys.append((str(path), stat.st_size if stat else None, stat.st_mtime_ns if stat else None))
        payload = json.dumps({
            "model": self.model, "prompt": request.prompt,
            "schema": request.response_schema, "images": image_keys,
            "image_contexts": request.image_contexts,
            "max_tokens": self.max_tokens, "thinking": self.thinking,
            "extra_body": self.extra_body,
            "reasoning_effort": self.reasoning_effort,
            "image_detail": self.image_detail,
        }, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return self.cache_dir / (hashlib.sha256(payload.encode("utf-8")).hexdigest() + ".json")

    @staticmethod
    def _retryable(exc: Exception) -> bool:
        """Retry transport/rate-limit/server failures, not bad credentials or schema requests."""
        status = getattr(exc, "status_code", None)
        if isinstance(status, int):
            return status in {408, 409, 429} or status >= 500
        text = str(exc).lower()
        return isinstance(exc, (TimeoutError, ConnectionError)) or any(
            marker in text for marker in ("timed out", "timeout", "temporarily unavailable", "connection reset")
        )

    def generate_json(self, request: GenerationRequest) -> GenerationResponse:
        call_id = request.metadata.get("call_id") or uuid.uuid4().hex
        start, timer = time.time(), time.perf_counter()
        cache_path = self._cache_path(request)
        if cache_path is not None and cache_path.is_file():
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            record_call(request, call_id=call_id, kind="local_cache", provider=cached["provider"],
                        requested_model=self.model, model=cached["model"], started_at=start,
                        duration_ms=(time.perf_counter()-timer)*1000, raw=cached["raw_text"], usage={},
                        system_prompt=_SYSTEM_MESSAGE)
            return GenerationResponse(
                cached["raw_text"], cached["parsed_json"], cached["provider"], cached["model"],
                {**cached.get("usage", {}), "cache_hit": True},
            )
        user_content: str | list[dict[str, Any]] = request.prompt
        if request.image_paths:
            if request.image_contexts and len(request.image_contexts) != len(request.image_paths):
                raise ValueError("image_contexts must have one entry per image_path")
            content: list[dict[str, Any]] = [{"type": "text", "text": request.prompt}]
            for index, image_path in enumerate(request.image_paths):
                path = Path(image_path).resolve()
                if not path.is_file():
                    raise FileNotFoundError(f"Image file does not exist: {path}")
                if request.image_contexts:
                    content.append({"type": "text", "text": request.image_contexts[index]})
                mime_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
                encoded = base64.b64encode(path.read_bytes()).decode("ascii")
                content.append({
                    "type": "image_url",
                    "image_url": {
                        "url": f"data:{mime_type};base64,{encoded}",
                        **({"detail": self.image_detail} if self.image_detail else {}),
                    },
                })
            user_content = content
        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            response = None
            response_usage: dict[str, Any] = {}
            raw = None
            error = None
            duration_ms = None
            start, timer = time.time(), time.perf_counter()
            try:
                response_format: dict[str, Any] = {"type": "json_object"}
                if self.use_json_schema:
                    response_format = {
                        "type": "json_schema",
                        "json_schema": {"name": "extraction_response", "strict": True, "schema": request.response_schema},
                    }
                request_kwargs: dict[str, Any] = {
                    "model": self.model,
                    "messages": [
                        {"role": "system", "content": _SYSTEM_MESSAGE},
                        {"role": "user", "content": user_content},
                    ],
                    "max_tokens": self.max_tokens,
                }
                if self.reasoning_effort:
                    request_kwargs["reasoning_effort"] = self.reasoning_effort
                if self.use_json_schema or self.json_mode:
                    request_kwargs["response_format"] = response_format
                # Native OpenAI endpoints do not accept vendor-specific
                # thinking fields. Compatible Chinese endpoints still receive
                # them when configured by the provider factory.
                if self.extra_body:
                    request_kwargs["extra_body"] = self.extra_body
                response = self.client.chat.completions.create(**request_kwargs)
                duration_ms = (time.perf_counter() - timer) * 1000
                response_usage = response.usage.model_dump() if response.usage is not None else {}
                raw = response.choices[0].message.content or ""
                if not raw.strip():
                    raise ValueError("Model returned empty content")
                parsed, json_repairs = parse_json_object(raw)
                if not isinstance(parsed, dict):
                    raise ValueError("Model JSON response must be an object")
                usage = response_usage
                if json_repairs:
                    usage = {**usage, "json_repairs": json_repairs}
                result = GenerationResponse(raw, parsed, self.provider_name, str(response.model or self.model), usage)
                if cache_path is not None:
                    cache_path.parent.mkdir(parents=True, exist_ok=True)
                    cache_payload = json.dumps({"raw_text": raw, "parsed_json": parsed, "provider": result.provider, "model": result.model, "usage": usage}, ensure_ascii=False)
                    # A process interruption must not leave a partial cache
                    # file that makes a later resume fail before the API call.
                    temporary = cache_path.with_suffix(f".{uuid.uuid4().hex}.tmp")
                    temporary.write_text(cache_payload, encoding="utf-8")
                    temporary.replace(cache_path)
                return result
            except Exception as exc:
                error = exc
                if response is not None:
                    try:
                        if response_usage:
                            setattr(exc, "usage", response_usage)
                        setattr(exc, "response_model", str(getattr(response, "model", None) or self.model))
                        choices = getattr(response, "choices", None) or []
                        if choices:
                            setattr(exc, "raw_text", getattr(choices[0].message, "content", None))
                            setattr(exc, "finish_reason", getattr(choices[0], "finish_reason", None))
                    except Exception:
                        pass
                last_error = exc
                if attempt >= self.max_retries or not self._retryable(exc):
                    raise
            finally:
                choices = getattr(response, "choices", None) or []
                record_call(request, call_id=call_id, kind="remote", provider=self.provider_name,
                            requested_model=self.model, model=str(getattr(response, "model", None) or self.model),
                            started_at=start, duration_ms=duration_ms if duration_ms is not None else (time.perf_counter()-timer)*1000,
                            raw=raw, usage=response_usage, api_attempt=attempt+1, error=error,
                            finish_reason=getattr(choices[0], "finish_reason", None) if choices else None,
                            reasoning_effort=self.reasoning_effort, system_prompt=_SYSTEM_MESSAGE)
            time.sleep(self.retry_backoff_seconds * (2 ** attempt))
        raise RuntimeError(f"LLM generation failed: {last_error}") from last_error
