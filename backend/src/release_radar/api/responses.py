"""HTTP API v2 response envelopes, error types, and request parsing helpers."""

from __future__ import annotations

import base64
import json
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class ApiError(Exception):
    """Structured HTTP error mapped directly to the standard API error envelope."""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def json_response(status_code: int, payload: Any) -> dict[str, Any]:
    """Build an API Gateway HTTP API v2 JSON response."""
    return {
        "statusCode": status_code,
        "headers": {
            "content-type": "application/json; charset=utf-8",
            "cache-control": "no-store",
        },
        "body": json.dumps(payload),
    }


def error_response(
    status_code: int,
    code: str,
    message: str,
    *,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Build the standard `{"error": {"code", "message", "request_id"}}` envelope."""
    return json_response(
        status_code,
        {
            "error": {
                "code": code,
                "message": message,
                "request_id": request_id,
            }
        },
    )


def parse_json_body(event: dict[str, Any]) -> dict[str, Any]:
    """Decode and parse a JSON object body from an API Gateway v2 event."""
    raw_body = event.get("body")
    if raw_body is None or raw_body == "":
        return {}
    if event.get("isBase64Encoded"):
        try:
            raw_body = base64.b64decode(raw_body).decode("utf-8")
        except Exception as exc:
            raise ApiError(400, "INVALID_BODY_ENCODING", "Invalid base64 request body.") from exc

    try:
        parsed = json.loads(raw_body)
    except json.JSONDecodeError as exc:
        raise ApiError(400, "INVALID_JSON", "Request body must be valid JSON.") from exc

    if not isinstance(parsed, dict):
        raise ApiError(400, "INVALID_JSON", "Request body must be a JSON object.")
    return parsed


def resolve_timezone(tz_param: str | None) -> tuple[str, ZoneInfo]:
    """Validate and resolve an IANA timezone string (defaulting to Europe/London)."""
    tz_name = (tz_param or "Europe/London").strip() or "Europe/London"
    try:
        return tz_name, ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ApiError(
            400,
            "INVALID_TIMEZONE",
            f"Unrecognized IANA timezone: '{tz_name}'.",
        ) from exc
