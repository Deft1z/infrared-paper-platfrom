from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from collections.abc import Callable

import mysql.connector

from infrared_extraction.llm import ReplayProvider, build_live_provider
from infrared_extraction.persistence import import_candidate_run
from .prescreen import prescreen_paper
from .runner import run_paper_workflow


LIVE_PROVIDERS = ("openai", "deepseek", "qwen", "glm", "custom")


def _task_mapping(values: list[str]) -> dict[str, Path]:
    mapping: dict[str, Path] = {}
    for value in values:
        if "=" not in value:
            raise SystemExit("--task-response must use TASK_ID=PATH")
        task_id, path = value.split("=", 1)
        mapping[task_id] = Path(path).resolve()
    return mapping


def _stage_callback() -> Callable[[Path], object]:
    def stage(run_dir: Path):
        password = os.getenv("INFRARED_MYSQL_PASSWORD")
        if password is None:
            raise RuntimeError("Set INFRARED_MYSQL_PASSWORD before using --stage-mysql")
        connection = mysql.connector.connect(
            host=os.getenv("INFRARED_MYSQL_HOST", "127.0.0.1"),
            port=int(os.getenv("INFRARED_MYSQL_PORT", "3306")),
            user=os.getenv("INFRARED_MYSQL_USER", "root"), password=password,
        )
        try:
            # Candidate staging is intentionally separate from formal 35-table
            # publication. A publication gate must be added explicitly later.
            return import_candidate_run(connection, run_dir)
        finally:
            connection.close()
    return stage


def main() -> None:
    parser = argparse.ArgumentParser(description="Run one paper through the replayable extraction workflow.")
    parser.add_argument("source_dir", type=Path)
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--provider", choices=("replay", *LIVE_PROVIDERS), default="replay")

    def planning_argument(name: str, **options) -> None:
        parser.add_argument(f"--planning-{name}", **options)
        # Older command lines and saved replay launchers keep working.
        legacy = {**options, "default": argparse.SUPPRESS, "help": argparse.SUPPRESS}
        parser.add_argument(f"--paper-map-{name}", dest=f"planning_{name}", **legacy)

    planning_argument("provider", choices=("same", *LIVE_PROVIDERS), default="same",
                      help="篇内抽取规划的模型供应商。same 默认共用专业抽取配置；指定供应商可启用规划专用配置。")
    planning_argument("model", help="指定篇内抽取规划使用的模型")
    planning_argument("response", type=Path, help="回放使用的篇内抽取规划结果")
    parser.add_argument("--task-response", action="append", default=[], help="TASK_ID=JSON_PATH; repeat for each replay task")
    parser.add_argument("--max-attempts", type=int, default=2)
    parser.add_argument("--max-workers", type=int, default=4, help="Concurrent independent extraction tasks")
    parser.add_argument("--cache-dir", type=Path, default=Path("data/model_cache"), help="On-disk response cache; use --no-cache to disable")
    parser.add_argument("--no-cache", action="store_true")
    parser.add_argument("--vision", action="store_true", help="Enrich figure evidence with a vision model before extraction planning")
    parser.add_argument("--vision-provider", choices=LIVE_PROVIDERS, default="deepseek", help="Vision provider (default: deepseek-flash)")
    parser.add_argument("--vision-evidence-id", action="append", default=[], help="Limit vision enrichment to this evidence ID; repeatable")
    parser.add_argument("--vision-limit", type=int, help="Maximum number of figure blocks to enrich")
    parser.add_argument("--vision-workers", type=int, default=1, help="Concurrent independent figure analyses")
    parser.add_argument("--stage-mysql", action="store_true", help="Stage candidates in the MySQL candidate store; not formal publication")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--engine", choices=("native", "langgraph"), default="native")
    parser.add_argument("--pause-after-plan", action="store_true", help="Persist a LangGraph checkpoint before extracting domain data")
    parser.add_argument("--task-name", help="Human-readable name for this execution")
    parser.add_argument("--no-prescreen", action="store_true", help="Bypass the local paper-level gate")
    parser.add_argument("--prescreen-only", action="store_true", help="Run only the local paper-level screen; make no model/API calls")
    args = parser.parse_args()
    if args.vision_workers < 1:
        parser.error("--vision-workers must be positive")
    if args.prescreen_only and args.no_prescreen:
        parser.error("--prescreen-only cannot be combined with --no-prescreen")

    prescreen = None
    if not args.no_prescreen:
        prescreen = prescreen_paper(args.source_dir, args.source_dir.resolve().name)
        args.run_dir.mkdir(parents=True, exist_ok=True)
        (args.run_dir / "paper_prescreen.json").write_text(
            json.dumps(prescreen, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
        )
        if args.prescreen_only:
            print(json.dumps({
                "status": prescreen["decision"], "prescreen": prescreen,
                "run_dir": str(args.run_dir.resolve()),
            }, ensure_ascii=False))
            return
        if not prescreen["send_to_ai"] and not (
            args.resume and (args.run_dir / "paper_map.json").is_file()
        ):
            print(json.dumps({
                "status": "SKIPPED_PRESCREEN", "prescreen": prescreen,
                "run_dir": str(args.run_dir.resolve()),
            }, ensure_ascii=False))
            return

    cache_dir = None if args.no_cache else args.cache_dir.resolve()
    if args.provider == "replay":
        if args.planning_response is None:
            raise SystemExit("回放需提供 --planning-response")
        responses = {"T00": args.planning_response.resolve(), **_task_mapping(args.task_response)}
        provider = ReplayProvider(responses)
        paper_map_provider = None
    else:
        provider = build_live_provider(args.provider, cache_dir=cache_dir)
        if args.planning_provider == "same" and args.planning_model is None:
            paper_map_provider = None
        elif args.planning_provider == "same":
            paper_map_provider = build_live_provider(
                args.provider, model_override=args.planning_model,
                cache_dir=cache_dir, purpose="planning", max_concurrency=1,
            )
        else:
            paper_map_provider = build_live_provider(
                args.planning_provider, model_override=args.planning_model,
                cache_dir=cache_dir, purpose="planning", max_concurrency=1,
            )

    vision_provider = None
    if args.vision:
        vision_provider = build_live_provider(
            args.vision_provider, cache_dir=cache_dir, purpose="vision", max_tokens_override=131072,
            max_concurrency=args.vision_workers,
        )

    result = run_paper_workflow(
        args.source_dir, args.run_dir, provider,
        max_attempts=args.max_attempts,
        stage_callback=_stage_callback() if args.stage_mysql else None,
        resume=args.resume, engine=args.engine, pause_after_plan=args.pause_after_plan, task_name=args.task_name,
        max_workers=args.max_workers,
        vision_provider=vision_provider,
        vision_evidence_ids=args.vision_evidence_id or None,
        vision_limit=args.vision_limit,
        paper_map_provider=paper_map_provider,
    )
    print(json.dumps({
        "status": result.status, "run_dir": str(result.run_dir),
        "task_ids": result.task_ids, "staged": result.staged,
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
