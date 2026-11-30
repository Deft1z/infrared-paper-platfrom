from __future__ import annotations

import argparse
import json
from pathlib import Path

from infrared_extraction.llm import build_live_provider
from .enricher import enrich_figure_blocks


def main() -> None:
    parser = argparse.ArgumentParser(description="Attach vision analyses to figure evidence blocks.")
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--provider", choices=["openai", "deepseek", "qwen", "glm", "custom"], default="deepseek")
    parser.add_argument("--evidence-id", action="append", default=[])
    parser.add_argument("--limit", type=int)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--no-prefilter", action="store_true", help="Send every selected figure to the vision model.")
    args = parser.parse_args()

    provider = build_live_provider(args.provider, purpose="vision", max_tokens_override=8192, max_concurrency=1)
    result = enrich_figure_blocks(
        args.run_dir,
        provider,
        evidence_ids=args.evidence_id or None,
        limit=args.limit,
        force=args.force,
        apply_prefilter=not args.no_prefilter,
    )
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
