"""Regenerate hashes for the currently frozen prompts and runtime schemas."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
FREEZE_PATH = ROOT / "configs" / "prompts" / "frozen_contract.json"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", required=True)
    parser.add_argument("--status")
    parser.add_argument("--purpose")
    parser.add_argument("--assembler-version")
    args = parser.parse_args()
    freeze = json.loads(FREEZE_PATH.read_text(encoding="utf-8"))
    freeze["freeze_version"] = args.version
    if args.status:
        freeze["status"] = args.status
    if args.purpose:
        freeze["purpose"] = args.purpose
    if args.assembler_version:
        freeze["assembler_version"] = args.assembler_version
    lock = json.loads((ROOT / "contracts" / "CONTRACT_LOCK.json").read_text(encoding="utf-8"))
    freeze["business_contract"] = {
        "path": "contracts/CONTRACT_LOCK.json",
        "lock_version": lock["lock_version"],
        "aggregate_sha256": lock["aggregate_sha256"],
    }
    for section in ("prompt_components", "runtime_schemas"):
        freeze[section] = {
            relative: sha256(ROOT / relative)
            for relative in freeze[section]
        }
    FREEZE_PATH.write_text(json.dumps(freeze, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"refreshed {FREEZE_PATH} as {args.version}")


if __name__ == "__main__":
    main()
