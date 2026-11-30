"""Fields of a locally normalized numeric observation that must survive export."""
from typing import Any


PROVENANCE_COLUMNS = {
    "Scalar_Method": "scalar_method",
    "Value_Qualifier": "value_qualifier",
    "Lower_Value": "lower_value",
    "Upper_Value": "upper_value",
    "Uncertainty_Minus": "uncertainty_minus",
    "Uncertainty_Plus": "uncertainty_plus",
    "Representative_Value": "representative_value",
    "Normalized_Unit": "normalized_unit",
}


def numeric_evidence(field: dict[str, Any]) -> dict[str, Any]:
    if not field.get("scalar_method"):
        return {}
    keys = (*PROVENANCE_COLUMNS.values(), "reported_statistic")
    return {key: field[key] for key in keys if field.get(key) is not None}
