"""Phase 2 placeholder Ingestion Lambda handler.

Provider ingestion, rate-limiting, and deduplication arrive in Phase 3.
"""

from __future__ import annotations

import json
import logging
from typing import Any

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Log the trigger event and return NOOP until Phase 3 ingestion is deployed."""
    logger.info(json.dumps({"message": "Phase 2 placeholder ingestion invoked", "event": event}))
    return {
        "status": "NOOP",
        "trigger": event.get("trigger") if isinstance(event, dict) else None,
    }
