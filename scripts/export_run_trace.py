"""Read one paper run and export its model attempts, resources and handoffs."""

import argparse
import json
from pathlib import Path
import sys

from infrared_extraction.langfuse_export import send_to_langfuse
from infrared_extraction.otlp_trace import to_otlp
from infrared_extraction.tracing import collect_run_trace


def write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--output", type=Path, help="Native JSON destination (default: stdout if no output is specified)")
    parser.add_argument("--otlp-output", type=Path, help="Write an offline OTLP/HTTP JSON trace request for Langfuse")
    parser.add_argument("--send-to-langfuse", action="store_true",
                        help="Submit this run to the Langfuse project configured in the environment")
    parser.add_argument("--otlp-include-content", action="store_true", help="Embed saved prompt/response text in OTLP spans")
    parser.add_argument("--pricing", type=Path, help='Optional JSON rate card keyed by provider and exact model, '
                        'e.g. {"my-provider":{"my-model":{"currency":"CNY","input_per_million":1,'
                        '"cached_input_per_million":0.2,"output_per_million":2}}}')
    args = parser.parse_args()
    pricing = json.loads(args.pricing.read_text(encoding="utf-8-sig")) if args.pricing else None
    if args.otlp_include_content and not (args.otlp_output or args.send_to_langfuse):
        parser.error("--otlp-include-content requires --otlp-output or --send-to-langfuse")
    if args.output and args.otlp_output and args.output.resolve() == args.otlp_output.resolve():
        parser.error("--output and --otlp-output must be distinct")
    value = collect_run_trace(args.run_dir, pricing=pricing)
    if args.output:
        write_json(args.output, value)
    if args.otlp_output or args.send_to_langfuse:
        try:
            payload = to_otlp(value, args.run_dir, include_content=args.otlp_include_content)
            if args.otlp_output:
                write_json(args.otlp_output, payload)
            if args.send_to_langfuse:
                send_to_langfuse(payload)
                print("Langfuse OTLP endpoint accepted the run trace.", file=sys.stderr)
        except ValueError as exc:
            parser.error(str(exc))
    if not args.output and not args.otlp_output and not args.send_to_langfuse:
        print(json.dumps(value, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
