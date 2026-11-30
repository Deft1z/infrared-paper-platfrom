"""Run-local model attempts and explicit workflow handoffs. Reading never updates a run."""

from __future__ import annotations

import hashlib
import json
import threading
import time
import uuid
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable


_LOCK = threading.Lock()


def _append(path: Path, event: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK, path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n")


def record_message(run_dir: Path, *, sender: str, recipient: str, kind: str, payload: dict,
                   evidence_ids: Iterable[str] = (), call_id: str | None = None) -> None:
    _append(Path(run_dir) / "agent_messages.jsonl", {
        "id": uuid.uuid4().hex, "timestamp": time.time(), "sender": sender, "recipient": recipient,
        "kind": kind, "payload": payload, "evidence_ids": list(evidence_ids), "call_id": call_id,
    })


def _save_text(directory: Path, value: str) -> str:
    # Content addressing deduplicates repeated prompts without sharing data between runs.
    path = Path("trace_text") / (hashlib.sha256(value.encode("utf-8")).hexdigest() + ".txt")
    absolute = directory / path
    with _LOCK:
        if not absolute.is_file():
            absolute.parent.mkdir(parents=True, exist_ok=True)
            temp = absolute.with_suffix(f".{uuid.uuid4().hex}.tmp")
            temp.write_bytes(value.encode("utf-8"))
            temp.replace(absolute)
    return path.as_posix()


def record_call(request: Any, *, call_id: str, kind: str, provider: str, requested_model: str,
                model: str, started_at: float, duration_ms: float, raw: str | None,
                usage: dict, api_attempt: int | None = None, error: Exception | None = None,
                finish_reason: str | None = None, reasoning_effort: str | None = None,
                system_prompt: str | None = None) -> None:
    raw_path = request.metadata.get("usage_log_path")
    if not raw_path:
        return
    path = Path(raw_path)
    ended_at = started_at + duration_ms / 1000
    event = {
        "id": uuid.uuid4().hex, "call_id": call_id, "kind": kind,
        "status": "failed" if error else "completed", "error_type": type(error).__name__ if error else None,
        "timestamp": ended_at, "started_at": started_at, "ended_at": ended_at, "duration_ms": duration_ms,
        "response_key": request.metadata.get("response_key"), "agent": request.metadata.get("agent"),
        "usage_kind": request.metadata.get("usage_kind", "text"), "outer_attempt": request.metadata.get("attempt"),
        "api_attempt": api_attempt, "provider": provider, "requested_model": requested_model,
        "response_model": model, "reasoning_effort": reasoning_effort, "finish_reason": finish_reason,
        "usage": usage, "prompt_path": _save_text(path.parent, request.prompt),
        "response_path": _save_text(path.parent, raw) if raw is not None else None,
        "system_prompt": system_prompt, "images": [str(image) for image in request.image_paths],
        "image_contexts": list(request.image_contexts),
    }
    _append(path, event)


def _rows(path: Path, issues: list[str], root: Path) -> Iterable[tuple[int, dict]]:
    if path.is_file():
        with path.open(encoding="utf-8-sig") as stream:
            for index, line in enumerate(stream, 1):
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                    if not isinstance(row, dict):
                        raise ValueError("expected object")
                except ValueError:
                    issues.append(f"{path.relative_to(root).as_posix()}:{index} invalid event")
                    continue
                yield index, row


def _run_ref(path: Path, root: Path) -> str | None:
    try:
        relative = path.resolve().relative_to(root)
    except ValueError:
        return None
    return relative.as_posix() if path.is_file() else None


def _number(*values: Any) -> int | float | None:
    return next((v for v in values if type(v) in (int, float) and v >= 0), None)


def _normalize(row: dict, path: Path, index: int, root: Path) -> dict:
    usage = row.get("usage") if isinstance(row.get("usage"), dict) else {}
    key = row.get("response_key") or path.parent.name
    outer = row.get("outer_attempt", row.get("attempt"))
    kind = row.get("kind") or ("replay" if row.get("provider") == "replay" else "local_cache" if usage.get("cache_hit") is True else "remote")
    local = kind in {"local_cache", "replay"}
    details = usage.get("prompt_tokens_details") or usage.get("input_tokens_details") or {}
    if local:
        inp = out = cached = cost = 0
        currency, cost_status = None, "no_new_charge"
    else:
        inp = _number(usage.get("prompt_tokens"), usage.get("input_tokens"))
        out = _number(usage.get("completion_tokens"), usage.get("output_tokens"))
        cached = _number(usage.get("prompt_cache_hit_tokens"), usage.get("cached_input_tokens"), details.get("cached_tokens"))
        cost = _number(usage.get("cost_usd"))
        currency = "USD" if cost is not None else usage.get("cost_currency")
        if cost is None and isinstance(currency, str) and currency:
            cost = _number(usage.get("cost_amount"), usage.get("cost"))
        cost_status = "reported" if cost is not None else "unknown"
    elapsed = row.get("elapsed_seconds")
    log = path.relative_to(root).as_posix()
    uid = row.get("id") or f"{log}:{index}"
    prompt_path = row.get("prompt_path")
    response_path = row.get("response_path")
    if "id" not in row:
        # The CLI stored the exact prompt/response under a deterministic stage key.
        token = hashlib.sha256(f"{key}:{outer or '1'}".encode()).hexdigest()[:12]
        prompt_path = f"codex_cli/{token}.prompt.txt"
        response_path = f"codex_cli/{token}.response.json"
        if not (path.parent / response_path).is_file() and isinstance(outer, int):
            response_path = f"model_attempt_{outer:02d}.raw.txt"
    return {
        **row, "id": uid, "call_id": row.get("call_id") or uid, "kind": kind,
        "agent": row.get("agent") or key, "response_key": key, "outer_attempt": outer,
        "api_attempt": row.get("api_attempt"), "model": row.get("response_model") or row.get("model") or row.get("requested_model"),
        "status": row.get("status") or "response_received", "started_at": row.get("started_at"),
        "ended_at": row.get("ended_at", row.get("timestamp")),
        "duration_ms": row.get("duration_ms", elapsed * 1000 if isinstance(elapsed, (int, float)) else None),
        "input_tokens": inp, "output_tokens": out, "cached_input_tokens": cached,
        "cost_amount": cost, "cost_currency": currency, "cost_status": cost_status, "log_path": log,
        "prompt_path": _run_ref(path.parent / prompt_path, root) if prompt_path else None,
        "response_path": _run_ref(path.parent / response_path, root) if response_path else None,
    }


def _span_ms(start: Any, end: Any) -> float | None:
    if start and end:
        try:
            return (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds() * 1000
        except (ValueError, TypeError):
            pass
    return None


def _supplement_attempts(root: Path, calls: list[dict], issues: list[str]) -> None:
    """Legacy validation logs duplicate API usage except for unlogged cache reads/replays."""
    observed: dict[tuple, list[dict]] = {}
    for call in calls:
        key = Path(call["log_path"]).parent.as_posix(), call["outer_attempt"]
        observed.setdefault(key, []).append(call)
    for attempts in observed.values():
        for call in attempts[:-1]:
            if call["response_path"] and Path(call["response_path"]).name.startswith("model_attempt_"):
                # Older writers retained only the final body of an outer attempt.
                call["response_path"] = None
    for path in sorted((root / "model").glob("**/attempts.jsonl")):
        stage = path.parent.relative_to(root).as_posix()
        for index, row in _rows(path, issues, root):
            attempt = row.get("attempt")
            matches = observed.get((stage, attempt))
            if matches:
                matches[-1]["validation_outcome"] = row.get("outcome")
                continue
            usage = row.get("usage") or {}
            provider = row.get("provider")
            if isinstance(attempt, int):
                meta = path.parent / f"model_attempt_{attempt:02d}.meta.json"
                if meta.is_file():
                    try:
                        saved = json.loads(meta.read_text(encoding="utf-8-sig"))
                        provider = saved.get("provider") or provider
                        usage = saved.get("usage") or usage
                        row["model"] = saved.get("model") or row.get("model")
                    except (ValueError, AttributeError):
                        issues.append(f"{meta.relative_to(root).as_posix()} invalid metadata")
            kind = "historical_attempt"
            if provider == "replay":
                kind = "replay"
            elif usage.get("cache_hit") is True:
                kind = "local_cache"
            # A validation failure alone does not prove that there was an API request.
            row.update(kind=kind, provider=provider, usage=usage, status=row.get("outcome"))
            calls.append(_normalize(row, path, index, root))


def _price(call: dict, pricing: dict) -> None:
    """Rates apply to the exact provider/model and to tokens per million."""
    if call["kind"] != "remote" or call["cost_status"] != "unknown":
        return
    rates = pricing.get(call.get("provider"), {}).get(call["model"], {})
    currency = rates.get("currency")
    inp, out, hits = call["input_tokens"], call["output_tokens"], call["cached_input_tokens"]
    input_rate = _number(rates.get("input_per_million"))
    output_rate = _number(rates.get("output_per_million"))
    cached_rate = _number(rates.get("cached_input_per_million"))
    if None in (inp, out, input_rate, output_rate) or not isinstance(currency, str) or not currency:
        return
    # Require an explicit policy for cache pricing, even when all endpoints omit cache counts.
    if (cached_rate is None and hits != 0) or (hits is None and cached_rate != input_rate):
        return
    hits = hits or 0
    if hits > inp or (call.get("usage") or {}).get("cache_write_input_tokens"):
        return
    amount = ((inp - hits) * input_rate + hits * (cached_rate or 0) + out * output_rate) / 1_000_000
    call.update(cost_amount=amount, cost_currency=currency, cost_status="estimated")


def _usage_totals(calls):
    """Complete and partial counts are separate; provider cache counts are included in input."""
    missing = 0
    received = []
    for call in calls:
        parts = [call[k] for k in ("input_tokens", "output_tokens") if call[k] is not None]
        if len(parts) == 2:
            received.append(sum(parts))
            continue
        reported = _number((call.get("usage") or {}).get("total_tokens"))
        if reported is not None:
            received.append(reported)
        else:
            missing += 1
            received.extend(parts)
    observed = sum(received) if received else None
    return {"total_tokens": observed if not missing else None, "observed_total_tokens": observed,
            "missing_token_counts": missing}


def _activities(root, issues):
    records = {}
    for _, e in _rows(root / "workflow_activity.jsonl", issues, root):
        item = records.setdefault(e["id"], {k: e[k] for k in ("id", "session_id", "kind", "name")})
        if e["phase"] == "start":
            item.update(started_at=e["timestamp"], ended_at=None, duration_ms=None, status="end_not_observed")
        else:
            item.update(ended_at=e["timestamp"], duration_ms=e["duration_ms"], status=e["status"])
    return list(records.values())


def _agent_usage(calls, messages, state, activities):
    grouped = defaultdict(list)
    handoffs = defaultdict(list)
    for call in calls:
        agent = "vision" if call.get("usage_kind") == "vision" else (call["agent"] or call.get("response_key") or "unknown")
        grouped[agent].append(call)
    for message in messages:
        if message.get("kind") in {"task_assignment", "task_result", "task_failure"}:
            agent = message["recipient"] if message["kind"] == "task_assignment" else message["sender"]
            handoffs[agent].append(message)
    agents = []
    planned = set(state.get("planned_task_ids") or [])
    for agent in sorted(set(grouped) | set(handoffs) | set(state.get("tasks", {})) | planned):
        entries = grouped[agent]
        events = handoffs[agent]
        assignments = {m["call_id"]: m for m in events if m.get("kind") == "task_assignment" and m.get("call_id")}
        receipts = {m["call_id"]: m for m in events if m.get("kind") in {"task_result", "task_failure"} and m.get("call_id")}
        active_ms = None
        scope = "task_assignments" if assignments else "model_attempts"
        if assignments and assignments.keys() == receipts.keys():
            active_ms = sum((receipts[k]["timestamp"] - v["timestamp"]) * 1000 for k, v in assignments.items())
        starts = [c["started_at"] for c in entries if c["started_at"] is not None]
        ends = [c["ended_at"] for c in entries if c["ended_at"] is not None]
        starts += [m["timestamp"] for m in assignments.values()]
        ends += [m["timestamp"] for m in receipts.values()]
        durations = [c["duration_ms"] for c in entries if c["duration_ms"] is not None]
        measured = sum(durations) if durations and len(durations) == len(entries) else None
        node = {"T00": ("stage", "plan_paper"), "vision": ("agent", "vision")}.get(agent)
        runs = [a for a in activities if (a["kind"], a["name"]) == node]
        if runs:
            starts = [a["started_at"] for a in runs if a.get("started_at") is not None]
            ends = [a["ended_at"] for a in runs if a["ended_at"] is not None]
            active_ms = sum(a["duration_ms"] for a in runs) if len(ends) == len(runs) else None
            scope = "planning_stage" if agent == "T00" else "vision_stage"
        task_type = next((m["payload"].get("task_type") for m in assignments.values()), None)
        def complete_sum(key):
            return sum(c[key] for c in entries) if entries and all(c[key] is not None for c in entries) else None
        agents.append({"agent": agent, "task_name": task_type or ("篇内抽取规划" if agent == "T00" else agent),
                       "status": state.get("tasks", {}).get(agent, {}).get("status") or (entries[-1]["status"] if entries else "PENDING"),
                       "started_at": min(starts, default=None), "ended_at": max(ends, default=None),
                       "elapsed_ms": measured if scope == "model_attempts" else active_ms, "model_duration_ms": measured,
                       "timing_scope": scope,
                       "input_tokens": complete_sum("input_tokens"), "output_tokens": complete_sum("output_tokens"),
                       "call_count": len(entries), "remote_attempt_count": sum(c["kind"] == "remote" for c in entries),
                       "assignment_count": len(assignments), **_usage_totals(entries)})
    return agents


def collect_run_trace(run_dir: Path, pricing: dict | None = None) -> dict:
    root = Path(run_dir).resolve()
    if not root.is_dir():
        raise NotADirectoryError(root)
    issues: list[str] = []
    calls = []
    # Scanning only single-run namespaces prevents a batch parent from mixing its children.
    logs = [root / "api_usage.jsonl", root / "vision" / "api_usage.jsonl",
            *sorted((root / "model").glob("**/api_usage.jsonl"))]
    for path in logs:
        for index, row in _rows(path, issues, root):
            calls.append(_normalize(row, path, index, root))
    _supplement_attempts(root, calls, issues)
    if pricing:
        for call in calls:
            _price(call, pricing)
    messages = [row for _, row in _rows(root / "agent_messages.jsonl", issues, root)]
    state = {}
    manifest = {}
    for name, data in (("workflow_state.json", state), ("run_manifest.json", manifest)):
        path = root / name
        if path.is_file():
            try:
                data.update(json.loads(path.read_text(encoding="utf-8-sig")))
            except (TypeError, ValueError):
                issues.append(f"{name} invalid object")
    calls.sort(key=lambda c: (c["started_at"] or c["ended_at"] or 0, c["log_path"]))
    messages.sort(key=lambda m: m.get("timestamp") or 0)
    remote = [c for c in calls if c["kind"] == "remote"]
    known_costs: dict[str, float] = {}
    for c in remote:
        if c["cost_amount"] is not None:
            currency = c["cost_currency"]
            known_costs[currency] = known_costs.get(currency, 0) + c["cost_amount"]
    def observed_sum(field: str):
        values = [c[field] for c in calls if c[field] is not None]
        return sum(values) if values else None
    summary = {
        "call_count": len(calls), "api_attempts": len(remote), "local_cache_hits": sum(c["kind"] == "local_cache" for c in calls),
        "replays": sum(c["kind"] == "replay" for c in calls), "message_count": len(messages),
        "input_tokens": observed_sum("input_tokens"), "output_tokens": observed_sum("output_tokens"),
        "cached_input_tokens": observed_sum("cached_input_tokens"),
        "unpriced_remote_calls": sum(c["cost_amount"] is None for c in remote), "costs_by_currency": known_costs,
        "estimated_remote_calls": sum(c["cost_status"] == "estimated" for c in remote),
        "historical_unclassified_attempts": sum(c["kind"] == "historical_attempt" for c in calls),
        "missing_token_counts": sum(c["input_tokens"] is None or c["output_tokens"] is None for c in remote),
        "duration_sum_ms": observed_sum("duration_ms"), "missing_durations": sum(c["duration_ms"] is None for c in calls),
        "workflow_elapsed_ms": _span_ms(state.get("started_at"), state.get("finished_at") or state.get("updated_at")),
    }
    run_id = state.get("run_id") or hashlib.sha256(f"{root}:{state.get('started_at', '')}".encode()).hexdigest()[:32]
    paper_id = manifest.get("paper_id") or state.get("paper_id") or root.name
    files = []
    inventory = root / "document_inventory.json"
    if inventory.is_file():
        try:
            files = json.loads(inventory.read_text(encoding="utf-8-sig"))["files"]
        except (ValueError, TypeError, KeyError):
            issues.append("document_inventory.json invalid inventory")
    metadata = manifest.get("metadata") or {}
    corpus = {"paper_id": paper_id, "title": metadata.get("title"), "abstract": metadata.get("abstracts") or metadata.get("abstract"),
              "source_dir": manifest.get("paper_dir"), "package_sha256": manifest.get("source_package_sha256"),
              "files": files, "evidence_block_count": manifest.get("evidence_count"),
              "evidence_blocks_path": "evidence_blocks.jsonl" if (root / "evidence_blocks.jsonl").is_file() else None}
    activities = _activities(root, issues)
    sessions = [a for a in activities if a["kind"] == "session"]
    agents = _agent_usage(calls, messages, state, activities)
    summary.update(_usage_totals(calls))
    if sessions and all(s.get("ended_at") is not None for s in sessions):
        gaps = [(s["status"], max(0, (n["started_at"] - s["ended_at"]) * 1000)) for s, n in zip(sessions, sessions[1:])]
        span = (sessions[-1]["ended_at"] - sessions[0]["started_at"]) * 1000
        summary.update(workflow_active_ms=sum(s["duration_ms"] for s in sessions),
                       workflow_pause_ms=sum(ms for status, ms in gaps if status == "PAUSED"),
                       workflow_between_sessions_ms=sum(ms for _, ms in gaps),
                       workflow_session_span_ms=span, workflow_elapsed_ms=span)
    else:
        summary.update(workflow_active_ms=None, workflow_pause_ms=None, workflow_between_sessions_ms=None,
                       workflow_session_span_ms=None)
    execution = {"engine": state.get("engine") or "native", "resume_count": state.get("resume_count"),
                 "checkpoint_file": "langgraph.sqlite" if (root / "langgraph.sqlite").is_file() else None,
                 "next_nodes": state.get("next_nodes"), "finished_at": state.get("finished_at"),
                 "sessions": sessions, "stages": [a for a in activities if a["kind"] == "stage"]}
    return {"paper_id": paper_id, "task_name": state.get("task_name"), "corpus": corpus,
            "agents": agents, "execution": execution,
            "run_id": run_id, "started_at": state.get("started_at"), "updated_at": state.get("updated_at"),
            "status": state.get("status"),
            "calls": calls, "messages": messages, "summary": summary, "read_issues": issues}
