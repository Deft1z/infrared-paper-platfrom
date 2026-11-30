"""Deterministic resolution of paper-local entity IDs.

The model uses short IDs in the extraction plan (S01/D01) because they are easier to
reason about inside one paper.  This module converts those temporary IDs to
globally unique IDs before a candidate is projected into the 35-table library.
It deliberately does not ask the model to invent identifiers.
"""

from __future__ import annotations

import re
from typing import Any


_SAMPLE_ID = re.compile(r"^S(?P<number>[0-9]{2,})$")
_DEVICE_ID = re.compile(r"^D(?P<number>[0-9]{2,})$")
_SAFE_PAPER_ID = re.compile(r"^[A-Za-z0-9_-]+$")


class EntityIdResolutionError(ValueError):
    """Raised when an extraction plan cannot produce a safe deterministic ID map."""


def _global_id(paper_id: str, entity_type: str, temporary_id: str) -> str:
    pattern = _SAMPLE_ID if entity_type == "sample" else _DEVICE_ID
    match = pattern.fullmatch(temporary_id)
    if not match:
        raise EntityIdResolutionError(
            f"Invalid {entity_type} temporary ID {temporary_id!r}; expected "
            f"{'SNN' if entity_type == 'sample' else 'DNN'}"
        )
    prefix = "S" if entity_type == "sample" else "D"
    number = int(match.group("number"))
    value = f"{prefix}-{paper_id}-{number:02d}"
    if len(value) > 64:
        raise EntityIdResolutionError(
            f"Global ID {value!r} is longer than the MySQL VARCHAR(64) contract"
        )
    return value


def build_entity_id_map(paper_id: str, paper_map: dict[str, Any]) -> dict[str, Any]:
    """Build a paper-scoped temporary-to-global entity ID map.

    The returned object is JSON serializable and is intended to be persisted as
    ``entity_id_map.json``.  The map also contains the explicit device-to-sample
    links from the extraction plan, translated to global IDs.
    """
    paper_id = str(paper_id)
    if not paper_id or not _SAFE_PAPER_ID.fullmatch(paper_id):
        raise EntityIdResolutionError(
            f"paper_id {paper_id!r} contains characters unsafe for a global ID"
        )

    entities: dict[str, dict[str, Any]] = {}
    by_type: dict[str, dict[str, str]] = {"sample": {}, "device": {}}
    for entity_type, key in (("sample", "samples"), ("device", "devices")):
        for entity in paper_map.get("entities", {}).get(key, []):
            temporary_id = str(entity.get("temp_id", ""))
            if temporary_id in entities:
                raise EntityIdResolutionError(
                    f"Temporary ID {temporary_id!r} is reused across entity types"
                )
            global_id = _global_id(paper_id, entity_type, temporary_id)
            item = {
                "entity_type": entity_type,
                "temporary_id": temporary_id,
                "global_id": global_id,
                "aliases": list(entity.get("aliases", [])),
                "object_type": entity.get("object_type", "material_sample" if entity_type == "sample" else "detector"),
                "inclusion_status": entity.get("inclusion_status", "include"),
                "source_state": entity.get("source_state", "uncertain"),
                "source_state_evidence_ids": list(entity.get("source_state_evidence_ids", [])),
            }
            entities[temporary_id] = item
            by_type[entity_type][temporary_id] = global_id

    links: list[dict[str, Any]] = []
    for entity in paper_map.get("entities", {}).get("devices", []):
        device_temp_id = str(entity.get("temp_id", ""))
        link = entity.get("sample_link") or {}
        sample_temp_id = link.get("sample_temp_id")
        if link.get("status") == "linked" and sample_temp_id:
            if sample_temp_id not in by_type["sample"]:
                raise EntityIdResolutionError(
                    f"Device {device_temp_id} links to unknown sample {sample_temp_id}"
                )
            links.append({
                "device_temp_id": device_temp_id,
                "device_id": by_type["device"].get(device_temp_id),
                "sample_temp_id": sample_temp_id,
                "sample_id": by_type["sample"][sample_temp_id],
                "status": "linked",
                "evidence_ids": list(link.get("evidence_ids", [])),
            })
        else:
            links.append({
                "device_temp_id": device_temp_id,
                "device_id": by_type["device"].get(device_temp_id),
                "sample_temp_id": None,
                "sample_id": None,
                "status": link.get("status", "unlinked"),
                "evidence_ids": list(link.get("evidence_ids", [])),
            })

    return {
        "schema_version": "1.0",
        "paper_id": paper_id,
        "id_policy": "{S|D}-{paper_id}-{paper_local_sequence}",
        "entities": entities,
        "by_type": by_type,
        "device_sample_links": links,
    }


def resolve_entity_id(
    temporary_id: Any,
    expected_type: str,
    id_map: dict[str, Any],
) -> tuple[str | None, str]:
    """Resolve one ID and report whether it is safe for the target column."""
    if temporary_id is None:
        return None, "missing"
    value = str(temporary_id)
    item = id_map.get("entities", {}).get(value)
    if item is None:
        item = next(
            (
                candidate
                for candidate in id_map.get("entities", {}).values()
                if candidate.get("global_id") == value
            ),
            None,
        )
        if item is not None and item.get("entity_type") == expected_type:
            return value, "already_global"
    if item is None:
        return None, "unknown_temporary_id"
    if item.get("entity_type") != expected_type:
        return None, "entity_type_mismatch"
    return str(item["global_id"]), "resolved"


def linked_sample_id(device_temporary_id: Any, id_map: dict[str, Any]) -> tuple[str | None, str]:
    """Return the globally resolved linked sample for one device, if explicit."""
    if device_temporary_id is None:
        return None, "missing_device"
    value = str(device_temporary_id)
    for link in id_map.get("device_sample_links", []):
        if link.get("device_temp_id") == value:
            return link.get("sample_id"), str(link.get("status", "unlinked"))
    return None, "device_not_in_map"
