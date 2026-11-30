from __future__ import annotations

import argparse
from pathlib import Path

from .paper_map import prepare_paper_map, validate_and_publish_paper_map


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepare and validate a paper-level LLM mining plan.")
    sub = parser.add_subparsers(dest="command", required=True)
    prepare = sub.add_parser("prepare", help="Build the provider-neutral Paper Map request and prompt")
    prepare.add_argument("run_dir", type=Path)
    validate = sub.add_parser("validate", help="Validate an LLM JSON response and publish review artifacts")
    validate.add_argument("run_dir", type=Path)
    validate.add_argument("response", type=Path)
    args = parser.parse_args()
    if args.command == "prepare":
        request, prompt = prepare_paper_map(args.run_dir)
        print(f"request={request}\nprompt={prompt}")
    else:
        paper_map, report, review = validate_and_publish_paper_map(args.response, args.run_dir)
        print(f"paper_map={paper_map}\nvalidation={report}\nreview={review}")


if __name__ == "__main__":
    main()
