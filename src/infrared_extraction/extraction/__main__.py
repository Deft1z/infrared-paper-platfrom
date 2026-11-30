from __future__ import annotations

import argparse
from pathlib import Path

from .task_builder import build_task, validate_and_publish_task_result


def main() -> None:
    parser = argparse.ArgumentParser(description="Build and validate schema-constrained professional extraction tasks.")
    sub = parser.add_subparsers(dest="command", required=True)
    build = sub.add_parser("build")
    build.add_argument("run_dir", type=Path)
    build.add_argument("task_id")
    validate = sub.add_parser("validate")
    validate.add_argument("run_dir", type=Path)
    validate.add_argument("task_id")
    validate.add_argument("response", type=Path)
    args = parser.parse_args()
    if args.command == "build":
        request, prompt = build_task(args.run_dir, args.task_id)
        print(f"request={request}\nprompt={prompt}")
    else:
        result, report, review = validate_and_publish_task_result(args.response, args.run_dir, args.task_id)
        print(f"result={result}\nvalidation={report}\nreview={review}")


if __name__ == "__main__":
    main()
