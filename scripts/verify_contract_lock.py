"""Verify the frozen extraction-contract fingerprint without dependencies."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
CONTRACT_ROOT = PROJECT_ROOT / "contracts"
LOCK_PATH = CONTRACT_ROOT / "CONTRACT_LOCK.json"
SECTION_ORDER = ("database", "schema", "vocab", "rules")


def digest_entries(entries: list[str]) -> str:
    payload = ("\n".join(entries) + "\n").encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def section_entries(section: str) -> list[str]:
    base = CONTRACT_ROOT / section
    entries: list[str] = []
    for path in sorted(
        (item for item in base.rglob("*") if item.is_file()),
        key=lambda item: item.relative_to(CONTRACT_ROOT).as_posix(),
    ):
        relative = path.relative_to(CONTRACT_ROOT).as_posix()
        file_hash = hashlib.sha256(path.read_bytes()).hexdigest()
        entries.append(f"{file_hash}  {relative}")
    return entries


def main() -> int:
    lock = json.loads(LOCK_PATH.read_text(encoding="utf-8"))
    all_entries: list[str] = []
    failures: list[str] = []

    for section in SECTION_ORDER:
        entries = section_entries(section)
        all_entries.extend(entries)
        actual_hash = digest_entries(entries)
        expected = lock["sections"][section]
        if len(entries) != expected["file_count"]:
            failures.append(
                f"{section}: file count {len(entries)} != {expected['file_count']}"
            )
        if actual_hash != expected["sha256"]:
            failures.append(
                f"{section}: sha256 {actual_hash} != {expected['sha256']}"
            )

    aggregate = digest_entries(all_entries)
    if len(all_entries) != lock["total_file_count"]:
        failures.append(
            f"aggregate: file count {len(all_entries)} != {lock['total_file_count']}"
        )
    if aggregate != lock["aggregate_sha256"]:
        failures.append(
            f"aggregate: sha256 {aggregate} != {lock['aggregate_sha256']}"
        )

    if failures:
        print("CONTRACT LOCK FAILED")
        for failure in failures:
            print(f"- {failure}")
        return 1

    print(
        "CONTRACT LOCK OK "
        f"version={lock['lock_version']} files={len(all_entries)} sha256={aggregate}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
