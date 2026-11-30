import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from infrared_extraction.llm import GenerationRequest, OpenAICompatibleProvider, ReplayProvider
from infrared_extraction.otlp_trace import to_otlp
from infrared_extraction.tracing import collect_run_trace, record_message


def request(run, task="T01"):
    return GenerationRequest("含证据的任务 " + task, {}, {
        "agent": task, "response_key": task, "attempt": 1,
        "usage_log_path": str(run / "model" / task / "api_usage.jsonl"),
    })


def response(content, usage):
    return SimpleNamespace(model="model-A", choices=[SimpleNamespace(
        message=SimpleNamespace(content=content), finish_reason="stop")],
        usage=SimpleNamespace(model_dump=lambda: usage))


class TracingTests(unittest.TestCase):
    def test_remote_retries_cache_and_replay_are_charged_once(self):
        with tempfile.TemporaryDirectory() as temp:
            run = Path(temp) / "run"
            client = Mock()
            client.chat.completions.create.side_effect = [TimeoutError(), response('{"x":1}', {
                "prompt_tokens": 100, "prompt_tokens_details": {"cached_tokens": 40},
                "completion_tokens": 20, "completion_tokens_details": {"reasoning_tokens": 6},
            })]
            provider = OpenAICompatibleProvider(api_key="test", base_url="https://example.invalid", model="model-A",
                                               client=client, cache_dir=Path(temp)/"cache", retry_backoff_seconds=0)
            req = request(run)
            provider.generate_json(req)
            self.assertTrue(provider.generate_json(req).usage["cache_hit"])
            ReplayProvider({"T01": {"x": 1}}).generate_json(req)
            prices = {"openai-compatible": {"model-A": {
                "input_per_million": 2, "cached_input_per_million": 1, "output_per_million": 5, "currency": "CNY"}}}
            trace = collect_run_trace(run, prices)
            calls, stats = trace["calls"], trace["summary"]
            self.assertEqual([r["kind"] for r in calls], ["remote", "remote", "local_cache", "replay"])
            self.assertEqual(calls[0]["call_id"], calls[1]["call_id"])
            self.assertEqual([r["api_attempt"] for r in calls], [1, 2, None, None])
            self.assertEqual(calls[0]["error_type"], "TimeoutError")
            self.assertIsNone(calls[0]["cost_amount"])
            self.assertEqual(calls[1]["cost_status"], "estimated")
            self.assertEqual(calls[2]["cost_amount"], 0)
            self.assertEqual(calls[3]["cost_status"], "no_new_charge")
            self.assertEqual((stats["input_tokens"], stats["output_tokens"], stats["cached_input_tokens"]), (100, 20, 40))
            self.assertAlmostEqual(stats["costs_by_currency"]["CNY"], 260/1_000_000)
            self.assertEqual(stats["unpriced_remote_calls"], 1)
            self.assertTrue(all(r["duration_ms"] >= 0 for r in calls))
            self.assertEqual((run / calls[1]["prompt_path"]).read_text(encoding="utf-8"), req.prompt)
            self.assertEqual((run / calls[1]["response_path"]).read_text(encoding="utf-8"), '{"x":1}')
            self.assertIsNone(calls[0]["response_path"])
            spans = to_otlp(trace, run)["resourceSpans"][0]["scopeSpans"][0]["spans"]
            self.assertEqual(len(spans), 5)
            attrs = [{p["key"]: p["value"]["stringValue"] for p in s["attributes"]} for s in spans]
            self.assertEqual([a["langfuse.observation.type"] for a in attrs], ["chain", "generation", "generation", "span", "span"])
            self.assertTrue(all(s["parentSpanId"] == spans[0]["spanId"] for s in spans[1:]))
            self.assertTrue(all(len(s["traceId"]) == 32 and len(s["spanId"]) == 16 for s in spans))
            self.assertEqual(spans[1]["status"]["code"], 2)
            self.assertNotIn("langfuse.observation.cost_details", attrs[1])
            self.assertNotIn("langfuse.observation.cost_details", attrs[2])
            self.assertNotIn("langfuse.observation.input", attrs[2])
            self.assertEqual(attrs[2]["langfuse.observation.metadata.cost_currency"], "CNY")
            self.assertEqual(json.loads(attrs[2]["langfuse.observation.usage_details"]), {"input":100,"output":20,"total":120})

    def test_invalid_json_retains_reported_cost_and_response(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            client = Mock()
            client.chat.completions.create.return_value = response("oops", {"cost_usd": 0.001, "prompt_tokens": 4})
            provider = OpenAICompatibleProvider(api_key="test", base_url="https://example.invalid", model="model-A", client=client)
            with self.assertRaises(ValueError):
                provider.generate_json(request(root))
            trace = collect_run_trace(root)
            event = trace["calls"][0]
            self.assertEqual((event["status"], event["cost_currency"], event["cost_status"]), ("failed", "USD", "reported"))
            self.assertEqual((root/event["response_path"]).read_text(), "oops")
            spans = to_otlp(trace, root, include_content=True)["resourceSpans"][0]["scopeSpans"][0]["spans"]
            attrs = {a["key"]: a["value"]["stringValue"] for a in spans[1]["attributes"]}
            self.assertEqual(json.loads(attrs["langfuse.observation.cost_details"]), {"total": 0.001})
            self.assertEqual(attrs["langfuse.observation.input"], request(root).prompt)
            self.assertEqual(attrs["langfuse.observation.output"], "oops")

    def test_parallel_papers_and_handoffs_are_isolated(self):
        with tempfile.TemporaryDirectory() as temp:
            batch = Path(temp)
            def invoke(item):
                paper, index = item
                run = batch / paper
                task = str(index)
                req = request(run, task)
                ReplayProvider({task: {"paper": paper}}).generate_json(req)
                record_message(run, sender=paper, recipient=task, kind="task_assignment", payload={"task": task},
                               evidence_ids=[task])
            with ThreadPoolExecutor(max_workers=4) as pool:
                list(pool.map(invoke, [(p, i) for i in range(4) for p in ("alpha", "beta")]))
            for paper in ("alpha", "beta"):
                trace = collect_run_trace(batch/paper)
                self.assertEqual(len(trace["calls"]), 4)
                self.assertEqual([m["sender"] for m in trace["messages"]], [paper]*4)
                self.assertTrue(all(json.loads((batch/paper/c["response_path"]).read_text())["paper"] == paper for c in trace["calls"]))
            self.assertFalse(collect_run_trace(batch)["calls"])

    def test_historical_rows_are_joined_without_rebilling_or_inventing_latency(self):
        with tempfile.TemporaryDirectory() as temp:
            run = Path(temp)
            log = run/"model"/"T01"
            log.mkdir(parents=True)
            line = {"outer_attempt": 1, "response_key": "T01", "api_attempt": 1,
                    "provider": "deepseek", "usage": {"prompt_tokens": 9, "completion_tokens": 3}}
            (log/"api_usage.jsonl").write_text(json.dumps(line)+"\n", encoding="utf-8")
            old_rows = [{"attempt":1, "outcome":"valid", "usage":line["usage"]},
                        {"attempt":2, "outcome":"valid", "provider":"deepseek", "usage":{"cache_hit":True,"prompt_tokens":9}},
                        {"attempt":3, "outcome":"failed", "error_type":"ValueError"}]
            (log/"attempts.jsonl").write_text("\n".join(map(json.dumps, old_rows)), encoding="utf-8")
            trace = collect_run_trace(run)
            self.assertEqual([c["kind"] for c in trace["calls"]], ["remote", "local_cache", "historical_attempt"])
            self.assertEqual(trace["summary"]["input_tokens"], 9)
            self.assertEqual(trace["summary"]["api_attempts"], 1)
            self.assertEqual(trace["summary"]["historical_unclassified_attempts"], 1)
            self.assertIsNone(trace["summary"]["duration_sum_ms"])
            self.assertFalse(trace["messages"])
            with self.assertRaisesRegex(ValueError, "No recorded timestamps"):
                to_otlp(trace, run)

    def test_offline_workflow_links_call_to_assignment_and_result(self):
        import pymupdf

        from infrared_extraction.ingest import ingest_paper
        from infrared_extraction.workflow import run_paper_workflow
        from test_extraction import valid_result
        from test_ingest import make_paper
        from test_planning import valid_map

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            paper = make_paper(root)
            # Supply a valid two-page input to run the actual source-quality gate.
            with pymupdf.open() as pdf:
                pdf.new_page()
                pdf.new_page()
                pdf.save(paper / "paper.pdf")
            ingest_paper(paper, root/"probe")
            ids = [json.loads(s)["evidence_id"] for s in (root/"probe/evidence_blocks.jsonl").read_text(encoding="utf-8").splitlines()]
            provider = ReplayProvider({"T00": valid_map("paper-001", ids), "T01": valid_result("paper-001", ids[1])})
            run = root / "run"
            run_paper_workflow(paper, run, provider, max_attempts=1)
            trace = collect_run_trace(run)
            self.assertEqual(trace["summary"]["api_attempts"], 0)
            self.assertEqual(trace["summary"]["replays"], 3)
            task = next(c for c in trace["calls"] if c["response_key"] == "T01")
            messages = [m for m in trace["messages"] if m["call_id"] == task["call_id"]]
            self.assertEqual([m["kind"] for m in messages], ["task_assignment", "task_result"])
            self.assertTrue(messages[0]["evidence_ids"])
            self.assertTrue((run / messages[1]["payload"]["result_path"]).is_file())
            self.assertTrue(any(m["kind"] == "task_failure" for m in trace["messages"]))
            spans = to_otlp(trace, run)["resourceSpans"][0]["scopeSpans"][0]["spans"]
            self.assertEqual(len(spans), 8)
            self.assertEqual(len({s["spanId"] for s in spans}), 8)
            events = [s for s in spans if any(a["value"].get("stringValue") == "event" for a in s["attributes"])]
            self.assertEqual(len(events), 4)
