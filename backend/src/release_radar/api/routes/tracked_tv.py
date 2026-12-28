"""Handlers for TMDB TV search and tracked TV show management (`/v1/search/tv`, `/v1/tracked/tv`)."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from typing import Any

from release_radar.api.responses import ApiError
from release_radar.common.http import HttpError
from release_radar.db.repository import ReleaseRadarRepository, utc_now_iso
from release_radar.providers.tmdb import TmdbProvider


def _parse_positive_int(raw: Any, field_name: str) -> int:
    if isinstance(raw, bool):
        raise ApiError(400, f"INVALID_{field_name.upper()}", f"{field_name} must be an integer.")
    try:
        val = int(raw)
    except (TypeError, ValueError) as exc:
        raise ApiError(
            400, f"INVALID_{field_name.upper()}", f"{field_name} must be an integer."
        ) from exc
    if val <= 0:
        raise ApiError(
            400,
            f"INVALID_{field_name.upper()}",
            f"{field_name} must be a positive integer.",
        )
    return val


def handle_search_tv(
    repo: ReleaseRadarRepository,
    tmdb_provider: TmdbProvider | None,
    user_id: str,
    query_params: Mapping[str, str],
) -> tuple[int, dict[str, Any]]:
    """Search TV shows on TMDB and annotate results with `is_tracked`."""
    query = (query_params.get("q") or "").strip()
    if not query:
        return 200, {"results": []}

    if tmdb_provider is None:
        raise ApiError(
            503,
            "TMDB_NOT_CONFIGURED",
            "TMDB API read token is not configured in SSM Parameter Store.",
        )

    tracked_ids = {s.tmdb_id for s in repo.list_tracked_tv(user_id)}
    results = tmdb_provider.search_tv_shows(query)
    for item in results:
        item["is_tracked"] = item["tmdb_id"] in tracked_ids

    return 200, {"results": results}


def handle_list_tracked_tv(
    repo: ReleaseRadarRepository,
    user_id: str,
) -> tuple[int, dict[str, Any]]:
    """List all currently tracked TV shows."""
    shows = repo.list_tracked_tv(user_id)
    return 200, {"items": [s.to_api_dict() for s in shows]}


def handle_add_tracked_tv(
    repo: ReleaseRadarRepository,
    tmdb_provider: TmdbProvider | None,
    user_id: str,
    body: Mapping[str, Any],
    *,
    today: date | None = None,
) -> tuple[int, dict[str, Any]]:
    """Track a TV show by TMDB ID and immediately hydrate upcoming/recent episode air dates."""
    tmdb_id = _parse_positive_int(body.get("tmdb_id"), "tmdb_id")
    if tmdb_provider is None:
        raise ApiError(
            503,
            "TMDB_NOT_CONFIGURED",
            "TMDB API read token is not configured in SSM Parameter Store.",
        )

    ref_today = today or datetime.now(UTC).date()
    lookback_floor = ref_today - timedelta(days=14)

    try:
        show, releases, superseded_sks = tmdb_provider.fetch_show_and_releases(
            tmdb_id, lookback_floor
        )
    except HttpError as exc:
        if exc.status_code == 404:
            raise ApiError(404, "TMDB_SHOW_NOT_FOUND", f"TMDB show {tmdb_id} not found.") from exc
        raise ApiError(
            502, "TMDB_UPSTREAM_ERROR", f"Failed to fetch TMDB show {tmdb_id}."
        ) from exc

    now_iso = utc_now_iso()
    saved = repo.put_tracked_tv(user_id, show, now_iso=now_iso)
    for rel in releases:
        repo.upsert_release(user_id, rel, now_iso=now_iso)
    if superseded_sks:
        repo.delete_releases_by_sks(user_id, superseded_sks)

    return 201, {
        "tracked": saved.to_api_dict(),
        "releases_hydrated": len(releases),
    }


def handle_delete_tracked_tv(
    repo: ReleaseRadarRepository,
    user_id: str,
    raw_tmdb_id: str,
) -> tuple[int, dict[str, Any]]:
    """Untrack a TV show and remove its associated timeline releases."""
    tmdb_id = _parse_positive_int(raw_tmdb_id, "tmdb_id")
    purged = repo.delete_tracked_tv(user_id, tmdb_id)
    return 200, {
        "deleted": True,
        "tmdb_id": tmdb_id,
        "releases_purged": purged,
    }
