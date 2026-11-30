from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from infrared_extraction.paths import resource_root
from typing import Any


FORMULAS = {
    "identity": lambda value: value, "nm_to_um": lambda value: value / 1000,
    "mm_to_um": lambda value: value * 1000, "um_to_nm": lambda value: value * 1000,
    "mm_to_nm": lambda value: value * 1_000_000, "s_to_min": lambda value: value / 60,
    "h_to_min": lambda value: value * 60, "s_to_h": lambda value: value / 3600,
    "min_to_s": lambda value: value * 60, "h_to_s": lambda value: value * 3600,
    "min_to_h": lambda value: value / 60, "K_to_C": lambda value: value - 273.15,
    "C_to_K": lambda value: value + 273.15,
    "mV_to_V": lambda value: value / 1000,
    "mA_to_A": lambda value: value / 1000,
    "uA_to_A": lambda value: value / 1_000_000,
    "nA_to_A": lambda value: value / 1_000_000_000,
    "kHz_to_Hz": lambda value: value * 1_000,
    "MHz_to_Hz": lambda value: value * 1_000_000,
    "GHz_to_Hz": lambda value: value * 1_000_000_000,
    "keV_to_eV": lambda value: value * 1_000,
    "mW_to_W": lambda value: value / 1000,
    "mTorr_to_Torr": lambda value: value / 1000,
    "mbar_to_Torr": lambda value: value * 0.750061683,
    "Pa_to_Torr": lambda value: value / 133.322368,
}
ALIASES = {
    "μm": "um", "µm": "um", "μs": "us", "µs": "us", "μA": "uA", "µA": "uA",
    "°C": "C", "sec": "s", "second": "s", "seconds": "s", "hour": "h", "hours": "h",
    "millivolt": "mV", "milliamperes": "mA", "milliamps": "mA", "microamp": "uA",
    "microamps": "uA", "nanoamp": "nA", "nanamps": "nA", "kilohertz": "kHz",
    "megahertz": "MHz", "gigahertz": "GHz", "millitorr": "mTorr", "mbar": "mbar",
    "pascal": "Pa", "pascals": "Pa", "kev": "keV", "ev": "eV", "mw": "mW",
}


GENERIC_TARGETS: tuple[tuple[str, str, dict[str, str]], ...] = (
    ("_um", "um", {"um": "identity", "nm": "nm_to_um", "mm": "mm_to_um"}),
    ("_nm", "nm", {"nm": "identity", "um": "um_to_nm", "mm": "mm_to_nm"}),
    ("_min", "min", {"min": "identity", "h": "h_to_min", "s": "s_to_min"}),
    ("_h", "h", {"h": "identity", "min": "min_to_h", "s": "s_to_h"}),
    ("_s", "s", {"s": "identity", "min": "min_to_s", "h": "h_to_s"}),
    ("_C", "C", {"C": "identity", "K": "K_to_C"}),
    ("_K", "K", {"K": "identity", "C": "C_to_K"}),
    ("_V", "V", {"V": "identity", "mV": "mV_to_V"}),
    ("_A", "A", {"A": "identity", "mA": "mA_to_A", "uA": "uA_to_A", "nA": "nA_to_A"}),
    ("_Hz", "Hz", {"Hz": "identity", "kHz": "kHz_to_Hz", "MHz": "MHz_to_Hz", "GHz": "GHz_to_Hz"}),
    ("_eV", "eV", {"eV": "identity", "keV": "keV_to_eV"}),
    ("_W", "W", {"W": "identity", "mW": "mW_to_W"}),
    ("_Torr", "Torr", {"Torr": "identity", "mTorr": "mTorr_to_Torr", "mbar": "mbar_to_Torr", "Pa": "Pa_to_Torr"}),
)


@lru_cache(maxsize=1)
def _rules() -> list[tuple[str, str, dict[str, str]]]:
    path = resource_root() / "contracts" / "rules" / "unit_conversion.yaml"
    text = path.read_text(encoding="utf-8")
    found = []
    for match in re.finditer(r'- field_pattern: "([^"]+)"\s+target_unit: ([^\s]+)\s+accepted_units: \{([^}]+)\}', text):
        accepted = {}
        for pair in match.group(3).split(","):
            unit, formula = pair.split(":", 1)
            accepted[unit.strip().strip('"')] = formula.strip()
        found.append((match.group(1), match.group(2), accepted))
    return found


def normalize_field_unit(table: str, field: str, value: Any, unit: str | None) -> tuple[Any, str | None, str | None]:
    if not isinstance(value, (int, float)) or not unit:
        return value, unit, None
    source_unit = ALIASES.get(unit.strip(), unit.strip())
    qualified = f"{table}.{field}"
    for pattern, target, accepted in _rules():
        suffix = pattern.removeprefix("*")
        if qualified.endswith(suffix) and source_unit in accepted:
            formula = accepted[source_unit]
            converted = FORMULAS[formula](value)
            return converted, target, f"local deterministic conversion: {source_unit}->{target} ({formula})"
    # The registry contains many numeric fields whose target unit is encoded in
    # the field name.  This conservative fallback covers only unambiguous
    # physical dimensions and never converts an unknown unit.
    for suffix, target, accepted in GENERIC_TARGETS:
        if field.endswith(suffix) and source_unit in accepted:
            formula = accepted[source_unit]
            converted = FORMULAS[formula](value)
            return converted, target, f"local deterministic generic conversion: {source_unit}->{target} ({formula})"
    return value, unit, None
