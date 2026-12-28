"""Low-level DynamoDB AttributeValue serializer and deserializer."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Any


def to_attr(value: Any) -> dict[str, Any]:
    """Convert a Python value into a low-level DynamoDB AttributeValue dict."""
    if value is None:
        return {"NULL": True}
    if isinstance(value, bool):
        return {"BOOL": value}
    if isinstance(value, (int, Decimal)):
        return {"N": str(value)}
    if isinstance(value, float):
        return {"N": str(Decimal(str(value)))}
    if isinstance(value, str):
        return {"S": value}
    if isinstance(value, (list, tuple)):
        return {"L": [to_attr(v) for v in value]}
    if isinstance(value, Mapping):
        return {"M": {str(k): to_attr(v) for k, v in value.items()}}
    raise TypeError(f"Unsupported DynamoDB value type: {type(value).__name__}")


def from_attr(attr: Mapping[str, Any]) -> Any:
    """Convert a low-level DynamoDB AttributeValue dict back into plain Python types."""
    if "NULL" in attr:
        return None
    if "BOOL" in attr:
        return bool(attr["BOOL"])
    if "S" in attr:
        return str(attr["S"])
    if "N" in attr:
        raw_num = str(attr["N"])
        dec = Decimal(raw_num)
        if dec == dec.to_integral_value() and "." not in raw_num and "e" not in raw_num.lower():
            return int(dec)
        return float(dec)
    if "L" in attr:
        return [from_attr(elem) for elem in attr["L"]]
    if "M" in attr:
        return {str(k): from_attr(v) for k, v in attr["M"].items()}
    if "SS" in attr:
        return list(attr["SS"])
    if "NS" in attr:
        return [int(n) if "." not in str(n) else float(n) for n in attr["NS"]]
    raise TypeError(f"Unsupported DynamoDB AttributeValue: {attr}")


def serialize_map(mapping: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Serialize a Python dict into a map of DynamoDB AttributeValues."""
    return {str(k): to_attr(v) for k, v in mapping.items()}


def deserialize_item(item: Mapping[str, Mapping[str, Any]] | None) -> dict[str, Any] | None:
    """Deserialize a DynamoDB item dict into a plain Python dict."""
    if not item:
        return None
    return {str(k): from_attr(v) for k, v in item.items()}
