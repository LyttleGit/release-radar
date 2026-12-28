"""Handlers for `GET /v1/releases` and `PATCH /v1/releases/{release_id}`."""

from __future__ import annotations

import urllib.parse
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from release_radar.api.responses import ApiError, resolve_timezone
from release_radar.db.models import (
    VALID_CATEGORIES,
    bucket_releases_for_timeline,
    parse_release_id,
)
from release_radar.db.repository import ReleaseNotFoundError, ReleaseRadarRepository


def handle_get_releases(
    repo: ReleaseRadarRepository,
    user_id: str,
    query_params: Mapping[str, str],
    *,
    now_utc: datetime | None = None,
) -> tuple[int, dict[str, Any]]:
    """Return chronological release timeline grouped into 4 date buckets."""
    category = (query_params.get("category") or "ALL").upper().strip()
    if category != "ALL" and category not in VALID_CATEGORIES:
        raise ApiError(
            400,
            "INVALID_CATEGORY",
            f"category must be one of ALL, MUSIC, TV, GAMES (got '{category}').",
        )

    inc_raw = (query_params.get("include_dismissed") or "false").lower().strip()
    if inc_raw not in ("true", "false", "1", "0"):
        raise ApiError(
            400,
            "INVALID_PARAMETER",
            "include_dismissed must be 'true' or 'false'.",
        )
    include_dismissed = inc_raw in ("true", "1")

    tz_name, tz_info = resolve_timezone(query_params.get("tz"))
    ref_utc = now_utc or datetime.now(UTC)
    today_local = ref_utc.astimezone(tz_info).date()

    # Include both the 14-day lookback window and the 1st of the current month
    # so current-month MONTH-precision items (`YYYY-MM-01`) are never skipped late in a month.
    fourteen_days_ago = (today_local - timedelta(days=14)).isoformat()
    first_of_month = today_local.replace(day=1).isoformat()
    query_floor = min(fourteen_days_ago, first_of_month)

    releases = repo.query_timeline(
        user_id,
        floor_sort_date=query_floor,
        category=category,
    )
    sections = bucket_releases_for_timeline(
        releases,
        today_local,
        include_dismissed=include_dismissed,
    )

    sync_status = repo.get_sync_status(user_id) or {}
    counts = {
        "total": sum(len(items) for items in sections.values()),
        "this_week": len(sections["this_week"]),
        "next_30_days": len(sections["next_30_days"]),
        "recently_dropped": len(sections["recently_dropped"]),
        "later": len(sections["later"]),
    }

    generated_iso = ref_utc.replace(microsecond=0).isoformat().replace("+00:00", "Z")
    return 200, {
        "generated_at": generated_iso,
        "timezone": tz_name,
        "last_synced_at": sync_status.get("completed_at"),
        "counts": counts,
        "sections": sections,
    }


def handle_patch_release(
    repo: ReleaseRadarRepository,
    user_id: str,
    raw_release_id: str,
    body: Mapping[str, Any],
) -> tuple[int, dict[str, Any]]:
    """Toggle `is_seen` and/or `is_dismissed` on a release card."""
    decoded_id = urllib.parse.unquote(raw_release_id or "").strip()
    try:
        category, canonical_id = parse_release_id(decoded_id)
    except ValueError as exc:
        raise ApiError(400, "INVALID_RELEASE_ID", str(exc)) from exc

    is_seen = body.get("is_seen")
    is_dismissed = body.get("is_dismissed")

    if is_seen is None and is_dismissed is None:
        raise ApiError(
            400,
            "INVALID_PAYLOAD",
            "Request body must include boolean 'is_seen' and/or 'is_dismissed'.",
        )
    if is_seen is not None and not isinstance(is_seen, bool):
        raise ApiError(400, "INVALID_PAYLOAD", "'is_seen' must be a boolean.")
    if is_dismissed is not None and not isinstance(is_dismissed, bool):
        raise ApiError(400, "INVALID_PAYLOAD", "'is_dismissed' must be a boolean.")

    try:
        updated = repo.update_release_user_state(
            user_id,
            category,
            canonical_id,
            is_seen=is_seen,
            is_dismissed=is_dismissed,
        )
    except ReleaseNotFoundError as exc:
        raise ApiError(404, "RELEASE_NOT_FOUND", str(exc)) from exc

    return 200, updated
