"""Handlers for `POST /v1/sync` (Force Refresh) and `GET /v1/sync/status`."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from release_radar.api.responses import ApiError
from release_radar.db.repository import ReleaseRadarRepository, SyncLockConflictError
from release_radar.ingestion.orchestrator import generate_run_id


def handle_trigger_sync(
    repo: ReleaseRadarRepository,
    lambda_client: Any,
    ingestion_function_name: str,
    user_id: str,
    *,
    now_utc: datetime | None = None,
) -> tuple[int, dict[str, Any]]:
    """Acquire the sync lock and asynchronously invoke the Ingestion Lambda (`202 Accepted`)."""
    ref_now = now_utc or datetime.now(UTC)
    started_at = ref_now.replace(microsecond=0).isoformat().replace("+00:00", "Z")
    run_id = generate_run_id(ref_now)

    try:
        repo.acquire_sync_lock(
            user_id,
            run_id=run_id,
            trigger="MANUAL",
            now_epoch=int(ref_now.timestamp()),
            now_iso=started_at,
        )
    except SyncLockConflictError as exc:
        raise ApiError(
            409,
            "SYNC_ALREADY_RUNNING",
            "An ingestion run is already in progress.",
        ) from exc

    payload_bytes = json.dumps({"trigger": "MANUAL", "run_id": run_id}).encode("utf-8")
    try:
        lambda_client.invoke(
            FunctionName=ingestion_function_name,
            InvocationType="Event",
            Payload=payload_bytes,
        )
    except Exception as exc:
        # Release the pre-acquired lock if async Lambda dispatch fails.
        repo.complete_sync_run(
            user_id,
            run_id=run_id,
            trigger="MANUAL",
            status="FAILED",
            started_at=started_at,
            stats={},
            error_message=f"Failed to invoke ingestion Lambda: {exc}",
            now_epoch=int(ref_now.timestamp()),
            now_iso=started_at,
        )
        raise ApiError(
            502,
            "SYNC_DISPATCH_FAILED",
            "Failed to trigger asynchronous ingestion run.",
        ) from exc

    return 202, {
        "run_id": run_id,
        "status": "RUNNING",
        "started_at": started_at,
    }


def handle_get_sync_status(
    repo: ReleaseRadarRepository,
    user_id: str,
) -> tuple[int, dict[str, Any]]:
    """Return current or most recent ingestion run status and statistics."""
    item = repo.get_sync_status(user_id)
    if not item:
        return 200, {
            "status": "IDLE",
            "active_run_id": None,
            "trigger": None,
            "started_at": None,
            "completed_at": None,
            "stats": None,
            "last_error": None,
        }

    return 200, {
        "status": item.get("status", "IDLE"),
        "active_run_id": item.get("active_run_id"),
        "trigger": item.get("trigger"),
        "started_at": item.get("started_at"),
        "completed_at": item.get("completed_at"),
        "stats": item.get("stats"),
        "last_error": item.get("last_error"),
    }
