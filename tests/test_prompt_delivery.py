"""Inspect SDK messages produced by a normal paper run without a network call."""

import hashlib
import json
import re
from types import SimpleNamespace

from examples.offline_demo.run_demo import EXAMPLE, make_source
from infrared_extraction.llm import OpenAICompatibleProvider
from infrared_extraction.workflow.runner import run_paper_workflow
from test_llm_provider import FakeCompletions


def test_live_adapter_delivers_project_prompts_and_matches_trace(tmp_path):
    source = tmp_path / "demo-cedar"
    make_source(source)
    messages = {}

    class CaptureSDK(FakeCompletions):
        def create(self, **kwargs):
            prompt = kwargs["messages"][-1]["content"]
            if "<entity_context>" in prompt:
                context = json.loads(re.search(r"<entity_context>(.*?)</entity_context>", prompt, re.S)[1])
                answer = {k: context[k] for k in ("schema_version", "task_type", "paper_id", "task_id")}
                answer.update(claims=[], unresolved=[], entity_revision_proposals=[])
                key = answer["task_id"]
            else:
                answer = json.loads((EXAMPLE / "planning_response.json").read_text(encoding="utf-8"))
                key = "T00"
            messages[key] = prompt
            self.content = json.dumps(answer)
            return super().create(**kwargs)

    client = SimpleNamespace(chat=SimpleNamespace(completions=CaptureSDK()))
    provider = OpenAICompatibleProvider(api_key="local-test", base_url="https://example.invalid",
                                        provider_name="deepseek", model="test-model", client=client, max_retries=0)
    run = tmp_path / "run"
    run_paper_workflow(source, run, provider)
    assert {"T00", "T01"} <= messages.keys()
    for prompt in messages.values():
        assert not re.search(r"paper[_ ]map|\{\{EXTRACTION_PLAN_(CONTRACT|INPUT)\}\}", prompt, re.I)
    assert "篇内抽取规划智能体" in messages["T00"]
    assert "材料生长与处理" in messages["T01"]
    fields = json.loads(re.search(r"<field_contracts>(.*?)</field_contracts>", messages["T01"], re.S)[1])
    assert [t["table"] for t in fields] == ["material.Sample_Master"]
    assert "跨节" in messages["T00"] and "record_key" in messages["T01"]
    assert "range_role=observation" in messages["T01"] and "range_midpoint" in messages["T01"]
    trace = json.loads((run / "run_report.json").read_text(encoding="utf-8"))
    for call in trace["calls"]:
        text = (run / call["prompt_path"]).read_text(encoding="utf-8")
        assert messages[call["response_key"]] == text
        assert "<project_skill_core>" in text
    plan_manifest = json.loads((run / "paper_map_prompt_manifest.json").read_text(encoding="utf-8"))
    assert plan_manifest["prompt_sha256"] == hashlib.sha256(messages["T00"].encode()).hexdigest()
    assert "configs/prompts/extraction_plan.md" in plan_manifest["component_paths"]
    sparse = json.loads(re.search(r"<response_contract>(.*?)</response_contract>", messages["T01"], re.S)[1])
    assert "claims" in sparse["required"] and "records" not in sparse["properties"]
