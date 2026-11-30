"""Run identity, exclusive execution and an optional durable LangGraph driver."""
from __future__ import annotations

import hashlib
import json
import os
import time
import uuid
from contextlib import contextmanager
from functools import wraps
from pathlib import Path
from typing import TypedDict

from infrared_extraction.ingest.pipeline import inventory_paper, sha256_file
from infrared_extraction.tracing import _append


@contextmanager
def measure_activity(directory, kind, name, session_id):
    """Retain a durable opening event even when a process dies inside a stage."""
    path = directory / "workflow_activity.jsonl"
    data = {"id": uuid.uuid4().hex, "session_id": session_id, "kind": kind, "name": name}
    timer = time.perf_counter()
    _append(path, {**data, "phase": "start", "timestamp": time.time()})
    outcome = {"status": "completed"}
    try:
        yield outcome
    except BaseException as exc:
        outcome.update(status="failed", error_type=type(exc).__name__)
        raise
    finally:
        _append(path, {**data, **outcome, "phase": "end", "timestamp": time.time(),
                       "duration_ms": (time.perf_counter() - timer) * 1000})


def tracked_stages(directory, stages, session_id):
    def track(name, fn):
        def execute():
            with measure_activity(directory, "stage", name, session_id):
                fn()
        return execute
    return {name: track(name, fn) for name, fn in stages.items()}


def atomic_json(path: Path, value: dict) -> None:
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


@contextmanager
def _run_lock(directory: Path):
    with (directory / ".workflow.lock").open("a+b") as stream:
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError(f"Another process holds this run directory: {directory}") from exc
        yield
        # Closing the descriptor releases the OS lock, including after a process crash.


def exclusive_run(fn):
    @wraps(fn)
    def execute(source_dir, run_dir, provider, **kwargs):
        source_dir, run_dir = Path(source_dir).resolve(), Path(run_dir).resolve()
        if run_dir.is_relative_to(source_dir):
            raise ValueError("The run directory must be outside the source package")
        run_dir.mkdir(parents=True, exist_ok=True)
        with _run_lock(run_dir):
            return fn(source_dir, run_dir, provider, **kwargs)
    return execute


def _provider_config(provider):
    if provider is None:
        return None
    selection = {k: getattr(provider, k, None) for k in
                 ("provider_name", "model", "reasoning_effort", "thinking", "max_tokens", "image_detail", "json_mode")}
    selection["adapter"] = type(provider).__name__
    return selection


def bind_run(source, directory, project_root, *, resume, engine, providers, options):
    path = directory / "run_binding.json"
    state_exists = (directory / "workflow_state.json").is_file()
    if (state_exists or path.is_file()) and not resume:
        raise ValueError("Use --resume for an existing run, or choose a new run directory")
    if not source.is_dir():
        raise FileNotFoundError(source)
    inventory = inventory_paper(source)
    content = "".join(f"{i.sha256}  {i.relative_path}\n" for i in inventory)
    binding = {"paper_id": source.name, "package_sha256": hashlib.sha256(content.encode()).hexdigest(),
               "contract_sha256": sha256_file(project_root / "contracts/CONTRACT_LOCK.json"),
               "prompt_sha256": sha256_file(project_root / "configs/prompts/frozen_contract.json"),
               "engine": engine, "providers": [_provider_config(p) for p in providers], "options": options}
    if engine == "native":
        # The original native API allows completing a different task subset or staging on resume.
        binding["options"] = {k: v for k, v in options.items() if k not in {"staging", "selected_tasks"}}
    if path.is_file():
        previous = json.loads(path.read_text(encoding="utf-8"))
        differences = [k for k, v in binding.items() if previous.get(k) != v]
        if differences:
            raise ValueError("Cannot reuse this checkpoint after changes to " + ", ".join(differences))
        return previous
    manifest_path = directory / "run_manifest.json"
    if resume and manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if manifest.get("source_package_sha256") != binding["package_sha256"] or manifest["paper_id"] != source.name:
            raise ValueError("Cannot resume with a different source package")
        if engine == "langgraph":
            raise ValueError("This historical run has no LangGraph binding; select native or a new run directory")
    binding["run_id"] = uuid.uuid4().hex
    atomic_json(path, binding)
    return binding


class _StageState(TypedDict, total=False):
    entry: str
    completed_stage: str


def require_langgraph():
    try:
        from langgraph.graph import StateGraph
        from langgraph.checkpoint.sqlite import SqliteSaver
    except ImportError as exc:
        raise RuntimeError('Install the workflow extra with pip install -e ".[workflow]"') from exc
    return StateGraph, SqliteSaver


def run_graph(run_dir, run_id, stages, resume, pause_after_plan, *, retry_failed, inspect_only=False):
    from langgraph.graph import END, START
    StateGraph, SqliteSaver = require_langgraph()
    builder = StateGraph(_StageState)

    def make_node(name, action):
        def execute(state):
            action()
            return {"completed_stage": name}
        return execute

    for name, action in stages.items():
        builder.add_node(name, make_node(name, action))
    builder.add_conditional_edges(START, lambda state: state["entry"], ["prepare_corpus", "extract_tasks"])
    for current, following in zip(stages, list(stages)[1:]):
        builder.add_edge(current, following)
    builder.add_edge("finalize", END)
    path = run_dir / "langgraph.sqlite"
    with SqliteSaver.from_conn_string(str(path)) as saver:
        graph = builder.compile(checkpointer=saver, interrupt_after=["plan_paper"] if pause_after_plan else [])
        config = {"configurable": {"thread_id": run_id}}
        snapshot = graph.get_state(config)
        if inspect_only:
            return list(snapshot.next) if snapshot.values else None
        if resume and snapshot.values:
            if snapshot.next:
                payload = None
            elif retry_failed:
                payload = {"entry": "extract_tasks"}
            else:
                return []
        else:
            payload = {"entry": "prepare_corpus"}
        graph.invoke(payload, config, durability="sync")
        return list(graph.get_state(config).next)


def save_report(run_dir):
    from infrared_extraction.tracing import collect_run_trace
    atomic_json(run_dir / "run_report.json", collect_run_trace(run_dir))
