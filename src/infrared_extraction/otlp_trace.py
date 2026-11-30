"""Offline OTLP/HTTP JSON encoding with Langfuse observation attributes."""

import hashlib
import json
from datetime import datetime
from pathlib import Path


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _attributes(fields: dict) -> list[dict]:
    return [{"key": key, "value": {"stringValue": value if isinstance(value, str) else _json(value)}}
            for key, value in fields.items() if value is not None]


def _unix_nano(stamp) -> int | None:
    if isinstance(stamp, str):
        try:
            stamp = datetime.fromisoformat(stamp).timestamp()
        except ValueError:
            return None
    return round(stamp * 1_000_000_000) if isinstance(stamp, (float, int)) and stamp > 0 else None


def _span_id(trace_id: str, key: str) -> str:
    return hashlib.sha256(f"{trace_id}:{key}".encode()).hexdigest()[:16]


def to_otlp(trace: dict, run_dir: Path, *, include_content: bool = False) -> dict:
    """Produce an ExportTraceServiceRequest. Untimed legacy records stay in the native trace."""
    run_dir = Path(run_dir).resolve()
    trace_id = trace["run_id"]
    root_id = _span_id(trace_id, "workflow")
    name = f"paper/{trace['paper_id']}"
    spans, untimed = [], []
    boundaries = [s for s in (_unix_nano(trace.get("started_at")), _unix_nano(trace.get("updated_at"))) if s]
    def child(key, label, start, end, fields, status, failure=None, client=False):
        code = 2 if failure else (1 if status in {"completed", "valid"} else 0)
        span = {"name": label, "traceId": trace_id, "spanId": _span_id(trace_id, key), "parentSpanId": root_id,
                "startTimeUnixNano": str(start), "endTimeUnixNano": str(end), "kind": 3 if client else 1,
                "attributes": _attributes(fields), "status": {"code": code}}
        if failure:
            span["status"]["message"] = str(failure)
        spans.append(span)
        boundaries.extend((start, end))

    for call in trace["calls"]:
        start, end = _unix_nano(call.get("started_at")), _unix_nano(call.get("ended_at"))
        if end is None and start is None:
            untimed.append(call["id"])
            continue
        duration = call.get("duration_ms")
        if start is None and duration is not None:
            start = end - round(duration * 1_000_000)
        if end is None and duration is not None:
            end = start + round(duration * 1_000_000)
        timed = start is not None and end is not None
        remote = call["kind"] == "remote"
        observation = "generation" if remote and timed else "span" if timed else "event"
        fields = {"langfuse.observation.type": observation,
                  "langfuse.observation.metadata.timing": "interval" if timed else "single_timestamp"}
        for k in ("id", "call_id", "response_key", "agent", "provider", "kind", "status", "validation_outcome", "api_attempt",
                  "outer_attempt", "cost_amount", "cost_currency", "cost_status", "cached_input_tokens",
                  "prompt_path", "response_path"):
            fields["langfuse.observation.metadata." + k] = call.get(k)
        if remote:
            fields["langfuse.observation.model.name"] = call.get("model")
            counts = {k: call[field] for k, field in (("input", "input_tokens"), ("output", "output_tokens"))
                      if call[field] is not None}
            if counts:
                if len(counts) == 2:
                    counts["total"] = counts["input"] + counts["output"]
                fields["langfuse.observation.usage_details"] = counts
            # Langfuse's native monetary field is USD; local estimates and other currencies remain explicit metadata.
            if call["cost_status"] == "reported" and call["cost_currency"] == "USD":
                fields["langfuse.observation.cost_details"] = {"total": call["cost_amount"]}
        if include_content:
            for field, attr in (("prompt_path", "input"), ("response_path", "output")):
                if call.get(field):
                    path = (run_dir / call[field]).resolve()
                    if path.is_relative_to(run_dir) and path.is_file():
                        fields["langfuse.observation." + attr] = path.read_text(encoding="utf-8")
        fail = (call.get("error_type") or call["status"]) if call["status"] == "failed" else None
        child("call:" + call["id"], f"{call['agent']}/{call['kind']}", start or end, end or start,
              fields, call["status"], fail, client=remote and timed)

    for message in trace["messages"]:
        when = _unix_nano(message.get("timestamp"))
        if not when:
            untimed.append(message.get("id"))
            continue
        fields = {"langfuse.observation.type": "event", "langfuse.observation.output": message.get("payload")}
        for key in ("sender", "recipient", "kind", "call_id", "evidence_ids"):
            fields["langfuse.observation.metadata." + key] = message.get(key)
        child("message:" + message["id"], f"{message['sender']} → {message['recipient']}: {message['kind']}",
              when, when, fields, None, "task_failure" if message["kind"] == "task_failure" else None)

    if not boundaries:
        raise ValueError("No recorded timestamps for an OTLP trace. Use the native JSON export for this run.")
    root_fields = {"langfuse.observation.type": "chain", "langfuse.trace.name": name,
                   "langfuse.trace.metadata.paper_id": trace["paper_id"],
                   "langfuse.trace.metadata.workflow_status": trace.get("status"),
                   "langfuse.trace.metadata.untimed_record_count": len(untimed),
                   "langfuse.trace.metadata.untimed_record_ids": untimed or None}
    root_status = {"code": {"COMPLETED": 1, "FAILED": 2}.get(trace.get("status"), 0)}
    root = {"traceId": trace_id, "spanId": root_id, "name": name, "kind": 1,
            "startTimeUnixNano": str(min(boundaries)), "endTimeUnixNano": str(max(boundaries)),
            "attributes": _attributes(root_fields), "status": root_status}
    return {"resourceSpans": [{"resource": {"attributes": _attributes({"service.name": "infrared-extraction"})},
                               "scopeSpans": [{"scope": {"name": "infrared_extraction.tracing"}, "spans": [root, *spans]}]}]}
