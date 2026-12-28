"""Phase 2 placeholder API Lambda handler.

Route handlers and DynamoDB/TMDB/IGDB integrations are implemented in Phase 3.
"""

from __future__ import annotations

import json
from typing import Any


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Return 501 Not Implemented until Phase 3 route handlers are deployed."""
    return {
        "statusCode": 501,
        "headers": {"content-type": "application/json"},
        "body": json.dumps(
            {
                "error": {
                    "code": "NOT_IMPLEMENTED",
                    "message": "Release Radar API is provisioned; route handlers arrive in Phase 3.",
                    "request_id": getattr(context, "aws_request_id", None),
                }
            }
        ),
    }
