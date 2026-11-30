"""CLI entry point for evidence-layer generation."""

from __future__ import annotations

import argparse
from pathlib import Path

from .pipeline import ingest_paper


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Build an inventory and stable evidence layer for one paper package."
    )
    parser.add_argument("paper_dir", type=Path)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument(
        "--figure-link-overrides",
        type=Path,
        help="Optional hash-guarded human decisions for ambiguous multi-caption figure blocks.",
    )
    args = parser.parse_args()
    result = ingest_paper(
        args.paper_dir,
        args.output_dir,
        figure_link_overrides=args.figure_link_overrides,
    )
    print(
        f"paper_id={result.paper_id} files={result.inventory_count} "
        f"evidence_blocks={result.evidence_count} output={result.output_dir}"
    )
    for warning in result.warnings:
        print(f"warning: {warning}")


if __name__ == "__main__":
    main()
