from __future__ import annotations

import unittest
import tempfile
import json
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch

from infrared_extraction.llm import GenerationRequest, OpenAICompatibleProvider, build_live_provider


class FakeUsage:
    def model_dump(self):
        return {"prompt_tokens": 10, "completion_tokens": 4, "total_tokens": 14}


class FakeCompletions:
    def __init__(self, content: str = '{"ok": true}') -> None:
        self.kwargs = None
        self.content = content

    def create(self, **kwargs):
        self.kwargs = kwargs
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=self.content))],
            model="deepseek-v4-pro", usage=FakeUsage(),
        )


class ProviderTests(unittest.TestCase):
    def test_openai_compatible_provider_requests_json_mode_and_records_usage(self) -> None:
        completions = FakeCompletions()
        client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
        provider = OpenAICompatibleProvider(
            api_key="test-only", base_url="https://example.invalid",
            model="deepseek-v4-pro", client=client,
        )
        result = provider.generate_json(GenerationRequest("return JSON", {"type": "object"}, {"response_key": "T00"}))
        self.assertEqual(result.parsed_json, {"ok": True})
        self.assertEqual(result.usage["total_tokens"], 14)
        self.assertEqual(completions.kwargs["response_format"], {"type": "json_object"})
        self.assertEqual(completions.kwargs["extra_body"], {"thinking": {"type": "disabled"}})
        self.assertNotIn("test-only", str(completions.kwargs))

    def test_provider_can_send_local_image_as_openai_compatible_image_part(self) -> None:
        completions = FakeCompletions()
        client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
        provider = OpenAICompatibleProvider(
            api_key="test-only", base_url="https://example.invalid",
            model="glm-5.3-flash", thinking=True,
            extra_body={"thinking": {"type": "enabled"}},
            provider_name="zhipu", client=client,
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            image_path = Path(temp_dir) / "figure.png"
            image_path.write_bytes(b"not-a-real-image-for-request-shape-test")
            result = provider.generate_json(GenerationRequest(
                "read this figure", {"type": "object"}, {"response_key": "figure"},
                image_paths=(image_path,),
            ))
        self.assertEqual(result.provider, "zhipu")
        content = completions.kwargs["messages"][1]["content"]
        self.assertEqual(content[0], {"type": "text", "text": "read this figure"})
        self.assertEqual(content[1]["type"], "image_url")
        self.assertTrue(content[1]["image_url"]["url"].startswith("data:image/png;base64,"))
        self.assertEqual(completions.kwargs["extra_body"], {"thinking": {"type": "enabled"}})

    def test_deepseek_image_request_uses_original_detail_and_max_reasoning(self) -> None:
        completions = FakeCompletions()
        client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
        provider = OpenAICompatibleProvider(
            api_key="test-only", base_url="https://example.invalid",
            model="deepseek-flash", thinking=True, reasoning_effort="max",
            image_detail="original", extra_body={"thinking": {"type": "enabled"}},
            provider_name="deepseek", client=client,
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            image_path = Path(temp_dir) / "figure.png"
            image_path.write_bytes(b"image-payload")
            provider.generate_json(GenerationRequest(
                "read this figure", {"type": "object"}, {"response_key": "figure"},
                image_paths=(image_path,),
            ))
        image_part = completions.kwargs["messages"][1]["content"][1]
        self.assertEqual(image_part["image_url"]["detail"], "original")
        self.assertEqual(completions.kwargs["reasoning_effort"], "max")
        self.assertEqual(completions.kwargs["extra_body"], {"thinking": {"type": "enabled"}})

    def test_live_deepseek_profile_sets_model_reasoning_and_image_detail(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            profile_path = Path(temp_dir) / "deepseek.local.json"
            profile_path.write_text(json.dumps({
                "api_key": "test-only", "base": "https://api.deepseek.com",
                "model": "deepseek-flash", "thinking": True,
                "reasoning_effort": "max", "image_detail": "original",
            }), encoding="utf-8")
            with patch.dict("os.environ", {"DEEPSEEK_PROFILE_FILE": str(profile_path)}, clear=False):
                provider = build_live_provider("deepseek")
        self.assertEqual(provider.model, "deepseek-flash")
        self.assertEqual(provider.reasoning_effort, "max")
        self.assertEqual(provider.image_detail, "original")

    def test_cache_key_changes_when_reasoning_effort_changes(self) -> None:
        completions = FakeCompletions()
        client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
        with tempfile.TemporaryDirectory() as temp_dir:
            request = GenerationRequest("return JSON", {"type": "object"}, {"response_key": "T01"})
            for effort in ("high", "max"):
                provider = OpenAICompatibleProvider(
                    api_key="test-only", base_url="https://example.invalid",
                    model="cache-model", reasoning_effort=effort,
                    client=client, cache_dir=Path(temp_dir),
                )
                provider.generate_json(request)
            self.assertEqual(len(list(Path(temp_dir).glob("*.json"))), 2)

    def test_provider_cache_avoids_duplicate_api_call(self) -> None:
        completions = FakeCompletions()
        client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
        with tempfile.TemporaryDirectory() as temp_dir:
            provider = OpenAICompatibleProvider(
                api_key="test-only", base_url="https://example.invalid",
                model="cache-model", client=client, cache_dir=Path(temp_dir),
            )
            request = GenerationRequest("return JSON", {"type": "object"}, {"response_key": "T01"})
            first = provider.generate_json(request)
            second = provider.generate_json(request)
            self.assertEqual(first.parsed_json, second.parsed_json)
            self.assertTrue(second.usage["cache_hit"])
            self.assertTrue(any(Path(temp_dir).rglob("*.json")))

    def test_provider_accepts_literal_control_character_in_json_string(self) -> None:
        completions = FakeCompletions('{"ok": "line1\nline2"}')
        client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
        provider = OpenAICompatibleProvider(
            api_key="test-only", base_url="https://example.invalid",
            model="compat-model", client=client,
        )
        result = provider.generate_json(GenerationRequest("return JSON", {"type": "object"}, {"response_key": "T03"}))
        self.assertEqual(result.parsed_json, {"ok": "line1\nline2"})
        self.assertIn("json_repairs", result.usage)

    def test_provider_keeps_first_object_when_endpoint_appends_extra_text(self) -> None:
        completions = FakeCompletions('{"ok": true}\n{"ignored": true}')
        client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
        provider = OpenAICompatibleProvider(
            api_key="test-only", base_url="https://example.invalid",
            model="compat-model", client=client,
        )
        result = provider.generate_json(GenerationRequest("return JSON", {"type": "object"}, {"response_key": "T04"}))
        self.assertEqual(result.parsed_json, {"ok": True})
        self.assertIn("extracted_first_json_object_from_wrapped_or_extra_text", result.usage["json_repairs"])


if __name__ == "__main__":
    unittest.main()
