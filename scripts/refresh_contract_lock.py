from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "contracts"


def entries(directory: Path) -> list[str]:
    entries = []
    for path in sorted(
        (item for item in directory.rglob("*") if item.is_file()),
        key=lambda item: item.relative_to(CONTRACTS).as_posix(),
    ):
        file_hash = hashlib.sha256(path.read_bytes()).hexdigest()
        entries.append(f"{file_hash}  {path.relative_to(CONTRACTS).as_posix()}")
    return entries


def digest(values: list[str]) -> str:
    return hashlib.sha256(("\n".join(values) + "\n").encode()).hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", required=True)
    args = parser.parse_args()
    path = CONTRACTS / "CONTRACT_LOCK.json"
    lock = json.loads(path.read_text(encoding="utf-8"))
    lock["lock_version"] = args.version
    aggregate_entries: list[str] = []
    total = 0
    for name in ("database", "schema", "vocab", "rules"):
        section_entries = entries(CONTRACTS / name)
        lock["sections"][name] = {"file_count": len(section_entries), "sha256": digest(section_entries)}
        aggregate_entries.extend(section_entries)
        total += len(section_entries)
    lock["total_file_count"] = total
    lock["aggregate_sha256"] = digest(aggregate_entries)
    index = json.loads((CONTRACTS / "schema" / "schema_index.json").read_text(encoding="utf-8"))
    # The frozen business schemas are the normative 35-table boundary. Runtime
    # evidence/unresolved structures are deliberately outside this count.
    boundary = lock["extraction_boundary"]
    boundary.pop("spec_field_count", None)
    boundary["normative_field_count"] = sum(item["field_count"] for item in index["schemas"])
    boundary["runtime_extension_field_count"] = 0
    path.write_text(json.dumps(lock, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"refreshed {path} as {args.version}")


if __name__ == "__main__":
    main()
