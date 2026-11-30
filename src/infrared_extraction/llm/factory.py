"""Build configured OpenAI-compatible providers from environment variables.

The workflow intentionally keeps credentials out of run artifacts.  This
module is shared by the one-paper CLI and the batch runner so model selection,
timeouts, retries, and cache policy cannot drift between entry points.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from infrared_extraction.paths import resource_root

from .provider import OpenAICompatibleProvider


def build_live_provider(
    kind: str,
    *,
    model_override: str | None = None,
    cache_dir: Path | None = None,
    purpose: str = "extract",
    max_tokens_override: int | None = None,
    max_concurrency: int | None = None,
) -> OpenAICompatibleProvider:
    """Create one provider using ``<PREFIX>_*`` environment settings.

    ``purpose`` is normally ``extract`` or ``paper_map``.  Purpose-specific
    variables override general variables only where they are defined.
    """
    kind = kind.lower()
    project_root = resource_root()
    settings = {
        "openai": {
            "prefix": "OPENAI", "key": "OPENAI_API_KEY",
            "base": "https://api.openai.com/v1", "model": "gpt-5.6",
            "provider": "openai", "thinking": False,
        },
        "deepseek": {
            "prefix": "DEEPSEEK", "key": "DEEPSEEK_API_KEY",
            "base": "https://api.deepseek.com", "model": "deepseek-flash",
            "provider": "deepseek", "thinking": True,
            "reasoning_effort": "max", "image_detail": "original",
        },
        "qwen": {
            "prefix": "DASHSCOPE", "key": "DASHSCOPE_API_KEY",
            "base": "https://dashscope.aliyuncs.com/compatible-mode/v1",
            "model": "qwen3.8-flash", "provider": "qwen", "thinking": False,
        },
        "glm": {
            "prefix": "ZHIPU", "key": "ZHIPU_API_KEY",
            "base": "https://open.bigmodel.cn/api/paas/v4",
            "model": "glm-5.3-flash", "provider": "zhipu", "thinking": True,
        },
    }
    # A local provider profile may contain the credential directly.  The file
    # is intentionally ignored by git; environment variables remain a
    # backwards-compatible fallback for CI and deployment environments.
    local_profile: dict[str, object] = {}
    if kind != "custom":
        profile_path = Path(os.getenv(f"{kind.upper()}_PROFILE_FILE", f"configs/models/{kind}.local.json"))
        if not profile_path.is_absolute():
            profile_path = project_root / profile_path
        if profile_path.is_file():
            try:
                loaded = json.loads(profile_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise RuntimeError(f"Could not load local model profile {profile_path}: {exc}") from exc
            if not isinstance(loaded, dict):
                raise RuntimeError(f"Local model profile must contain a JSON object: {profile_path}")
            local_profile = loaded
            item = settings.get(kind)
            if item is not None:
                for field in (
                    "base", "model", "timeout_seconds", "max_tokens", "max_retries",
                    "retry_backoff_seconds", "thinking", "reasoning_effort", "image_detail",
                ):
                    if field in loaded:
                        item[field] = loaded[field]
                if loaded.get("provider"):
                    item["provider"] = loaded["provider"]
    if kind == "custom":
        profile_path = Path(os.getenv("CUSTOM_PROFILE_FILE", "configs/models/custom.json"))
        if not profile_path.is_absolute():
            profile_path = project_root / profile_path
        profile: dict[str, object] = {}
        if profile_path.is_file():
            try:
                loaded = json.loads(profile_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise RuntimeError(f"Could not load custom model profile {profile_path}: {exc}") from exc
            if not isinstance(loaded, dict):
                raise RuntimeError(f"Custom model profile must contain a JSON object: {profile_path}")
            profile = loaded
        settings[kind] = {
            "prefix": "CUSTOM",
            "key": str(profile.get("api_key_env") or "CUSTOM_API_KEY"),
            "base": str(profile.get("base_url") or ""),
            "model": str(profile.get("model") or ""),
            "provider": str(profile.get("provider_name") or "custom-compatible"),
            "thinking": bool(profile.get("thinking", False)),
            "reasoning_effort": profile.get("reasoning_effort"),
            "image_detail": profile.get("image_detail"),
            "paper_map_model": str(profile.get("paper_map_model") or profile.get("model") or ""),
            "json_mode": bool(profile.get("json_mode", True)),
            "extra_body": profile.get("extra_body", {}),
            "timeout_seconds": profile.get("timeout_seconds", 180),
            "max_tokens": profile.get("max_tokens", 16384),
            "max_retries": profile.get("max_retries", 2),
            "retry_backoff_seconds": profile.get("retry_backoff_seconds", 1.0),
        }
    if kind not in settings:
        raise ValueError(f"Unsupported live provider: {kind}")
    if kind == "glm" and not os.getenv("ZHIPU_API_KEY"):
        # Keep compatibility with the earlier name used in the project.
        settings[kind]["key"] = "GLM_API_KEY"
    item = settings[kind]
    prefix = str(item["prefix"])
    configured_key = local_profile.get("api_key")
    configured_key_env = str(local_profile.get("api_key_env") or item["key"])
    key = str(configured_key) if configured_key else os.getenv(configured_key_env)
    if not key:
        raise RuntimeError(
            f"Configure api_key in configs/models/{kind}.local.json "
            f"or set {configured_key_env} before using the {kind} provider"
        )

    purpose_suffix = "_PAPER_MAP" if purpose == "paper_map" else ""
    base_url = os.getenv(f"{prefix}{purpose_suffix}_BASE_URL", os.getenv(f"{prefix}_BASE_URL", str(item["base"])))
    default_model = str(item.get("paper_map_model") or item["model"]) if purpose == "paper_map" else str(item["model"])
    if purpose == "paper_map" and kind == "qwen" and not item.get("paper_map_model"):
        default_model = "qwen3.8-max"
    if kind == "custom" and not base_url:
        raise RuntimeError("Set CUSTOM_BASE_URL or configure base_url in configs/models/custom.json")
    if kind == "custom" and not (
        model_override
        or os.getenv(f"{prefix}{purpose_suffix}_MODEL")
        or os.getenv(f"{prefix}_MODEL")
        or default_model
    ):
        raise RuntimeError("Set CUSTOM_MODEL or configure model in configs/models/custom.json")
    model = model_override or os.getenv(
        f"{prefix}{purpose_suffix}_MODEL",
        os.getenv(f"{prefix}_MODEL", default_model),
    )
    timeout_suffix = "_PAPER_MAP" if purpose == "paper_map" else "_VISION" if purpose == "vision" else ""
    default_timeout = 600 if purpose == "vision" else 240 if purpose == "paper_map" else 180
    timeout = float(os.getenv(
        f"{prefix}{timeout_suffix}_TIMEOUT_SECONDS",
        os.getenv(f"{prefix}_TIMEOUT_SECONDS", str(item.get("timeout_seconds", default_timeout))),
    ))
    max_tokens = max_tokens_override or int(os.getenv(
        f"{prefix}{purpose_suffix}_MAX_TOKENS",
        os.getenv(f"{prefix}_MAX_TOKENS", str(item.get("max_tokens", 16384 if purpose == "paper_map" else 32768))),
    ))
    thinking = os.getenv(
        f"{prefix}{purpose_suffix}_THINKING",
        os.getenv(f"{prefix}_THINKING", "enabled" if item["thinking"] else "disabled"),
    ).lower() == "enabled"
    reasoning_effort = os.getenv(
        f"{prefix}{purpose_suffix}_REASONING_EFFORT",
        os.getenv(f"{prefix}_REASONING_EFFORT", str(item.get("reasoning_effort") or "")),
    ).strip() or None
    retries = int(os.getenv(f"{prefix}_MAX_RETRIES", str(item.get("max_retries", 2))))
    backoff = float(os.getenv(f"{prefix}_RETRY_BACKOFF_SECONDS", str(item.get("retry_backoff_seconds", 1.0))))
    concurrency = max_concurrency
    if concurrency is None and os.getenv(f"{prefix}_MAX_CONCURRENCY"):
        concurrency = max(1, int(os.environ[f"{prefix}_MAX_CONCURRENCY"]))
    extra_body = (
        dict(item.get("extra_body") or {}) if kind == "custom"
        else {} if kind == "openai"
        else {"thinking": {"type": "enabled" if thinking else "disabled"}}
    )
    json_mode = os.getenv(f"{prefix}_JSON_MODE", "enabled" if item.get("json_mode", True) else "disabled").lower() != "disabled"
    return OpenAICompatibleProvider(
        api_key=key,
        base_url=base_url,
        model=str(model),
        timeout_seconds=timeout,
        max_tokens=max_tokens,
        thinking=thinking,
        reasoning_effort=reasoning_effort,
        image_detail=str(item["image_detail"]) if item.get("image_detail") else None,
        extra_body=extra_body,
        json_mode=json_mode,
        provider_name=str(item["provider"]),
        max_concurrency=concurrency,
        max_retries=retries,
        retry_backoff_seconds=backoff,
        cache_dir=(cache_dir / kind / purpose) if cache_dir else None,
    )
