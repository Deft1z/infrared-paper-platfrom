"""Verify the prompt/runtime-schema freeze used by regression runs."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
FREEZE_PATH = ROOT / "configs" / "prompts" / "frozen_contract.json"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify(root: Path = ROOT) -> list[str]:
    freeze = json.loads((root / "configs" / "prompts" / "frozen_contract.json").read_text(encoding="utf-8"))
    failures: list[str] = []
    lock = json.loads((root / "contracts" / "CONTRACT_LOCK.json").read_text(encoding="utf-8"))
    expected_lock = freeze["business_contract"]
    if lock.get("lock_version") != expected_lock["lock_version"]:
        failures.append(f"business contract version {lock.get('lock_version')} != {expected_lock['lock_version']}")
    if lock.get("aggregate_sha256") != expected_lock["aggregate_sha256"]:
        failures.append("business contract aggregate hash differs from the freeze")
    for section in ("prompt_components", "runtime_schemas"):
        for relative, expected in freeze[section].items():
            path = root / relative
            if not path.is_file():
                failures.append(f"missing frozen file: {relative}")
                continue
            actual = sha256(path)
            if actual != expected:
                failures.append(f"{relative}: sha256 {actual} != {expected}")
    return failures


def main() -> int:
    failures = verify()
    if failures:
        print("PROMPT FREEZE FAILED")
        for failure in failures:
            print(f"- {failure}")
        return 1
    freeze = json.loads(FREEZE_PATH.read_text(encoding="utf-8"))
    print(f"PROMPT FREEZE OK version={freeze['freeze_version']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
