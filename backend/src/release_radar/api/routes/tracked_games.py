"""Handlers for placeholder-ready IGDB Games search and tracked games CRUD."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from typing import Any

from release_radar.api.responses import ApiError
from release_radar.db.models import CanonicalRelease, TrackedGame
from release_radar.db.repository import ReleaseRadarRepository, utc_now_iso
from release_radar.providers.base import is_on_or_after_floor, parse_partial_release_date
from release_radar.providers.igdb import IgdbProvider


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


def _manual_game_id(title: str) -> int:
    digest = hashlib.sha256(title.strip().lower().encode("utf-8")).hexdigest()
    return 900_000_000 + (int(digest[:8], 16) % 99_999_999)


def handle_search_games(
    repo: ReleaseRadarRepository,
    igdb_provider: IgdbProvider | None,
    user_id: str,
    query_params: Mapping[str, str],
) -> tuple[int, dict[str, Any]]:
    """Search IGDB for games, returning a graceful placeholder response if IGDB is unconfigured."""
    if igdb_provider is None:
        return 200, {
            "provider_configured": False,
            "results": [],
        }

    query = (query_params.get("q") or "").strip()
    if not query:
        return 200, {
            "provider_configured": True,
            "results": [],
        }

    tracked_ids = {g.igdb_id for g in repo.list_tracked_games(user_id)}
    results = igdb_provider.search_games(query)
    for item in results:
        item["is_tracked"] = item["igdb_id"] in tracked_ids

    return 200, {
        "provider_configured": True,
        "results": results,
    }


def handle_list_tracked_games(
    repo: ReleaseRadarRepository,
    igdb_provider: IgdbProvider | None,
    user_id: str,
) -> tuple[int, dict[str, Any]]:
    """List all tracked games (IGDB-backed and manual placeholder entries)."""
    games = repo.list_tracked_games(user_id)
    return 200, {
        "provider_configured": igdb_provider is not None,
        "items": [g.to_api_dict() for g in games],
    }


def handle_add_tracked_game(
    repo: ReleaseRadarRepository,
    igdb_provider: IgdbProvider | None,
    user_id: str,
    body: Mapping[str, Any],
    *,
    today: date | None = None,
) -> tuple[int, dict[str, Any]]:
    """Track a game via IGDB ID (when configured) or via manual placeholder fields."""
    ref_today = today or datetime.now(UTC).date()
    lookback_floor = ref_today - timedelta(days=14)
    now_iso = utc_now_iso()

    custom_title = str(body.get("custom_title") or "").strip()
    raw_igdb_id = body.get("igdb_id")

    if raw_igdb_id is not None and not custom_title:
        igdb_id = _parse_positive_int(raw_igdb_id, "igdb_id")
        if igdb_provider is None:
            raise ApiError(
                503,
                "IGDB_NOT_CONFIGURED",
                (
                    "IGDB / Twitch credentials are not configured yet. "
                    "Provide 'custom_title' to add a placeholder game."
                ),
            )

        games, releases = igdb_provider.fetch_games_and_releases([igdb_id], lookback_floor)
        if not games:
            raise ApiError(404, "IGDB_GAME_NOT_FOUND", f"IGDB game {igdb_id} not found.")

        saved = repo.put_tracked_game(user_id, games[0], now_iso=now_iso)
        for rel in releases:
            repo.upsert_release(user_id, rel, now_iso=now_iso)
        return 201, {
            "tracked": saved.to_api_dict(),
            "releases_hydrated": len(releases),
        }

    if not custom_title:
        raise ApiError(
            400,
            "INVALID_PAYLOAD",
            "Provide 'igdb_id' (integer) or 'custom_title' (string).",
        )

    gid = (
        _parse_positive_int(raw_igdb_id, "igdb_id")
        if raw_igdb_id is not None
        else _manual_game_id(custom_title)
    )
    raw_platforms = body.get("platforms")
    platforms = (
        [str(p).strip() for p in raw_platforms if str(p).strip()]
        if isinstance(raw_platforms, list)
        else []
    )
    rel_date, precision = parse_partial_release_date(body.get("release_date"))
    cover_url = body.get("cover_url")
    cover_str = str(cover_url).strip() if isinstance(cover_url, str) and cover_url.strip() else None

    manual_game = TrackedGame(
        igdb_id=gid,
        title=custom_title,
        cover_url=cover_str,
        platforms=platforms,
        release_status="MANUAL",
        release_date=None if rel_date == "TBD" else rel_date,
    )
    saved = repo.put_tracked_game(user_id, manual_game, now_iso=now_iso)

    hydrated = 0
    if is_on_or_after_floor(rel_date, precision, lookback_floor):
        cid = f"IGDB_{gid}"
        subtitle = ", ".join(platforms[:4]) if platforms else "Tracked Game"
        release = CanonicalRelease(
            category="GAMES",
            canonical_id=cid,
            release_subtype="GAME",
            title=custom_title,
            subtitle=subtitle,
            parent_ref=f"TRACKED#GAMES#IGDB#{gid}",
            release_date=rel_date,
            date_precision=precision,
            artwork_url=cover_str,
            external_url=None,
            sources=["Manual"],
            source_refs={"Manual": {"id": str(gid), "url": "", "raw_title": custom_title}},
        )
        repo.upsert_release(user_id, release, now_iso=now_iso)
        hydrated = 1

    return 201, {
        "tracked": saved.to_api_dict(),
        "releases_hydrated": hydrated,
    }


def handle_delete_tracked_game(
    repo: ReleaseRadarRepository,
    user_id: str,
    raw_igdb_id: str,
) -> tuple[int, dict[str, Any]]:
    """Untrack a game and purge its associated timeline release items."""
    igdb_id = _parse_positive_int(raw_igdb_id, "igdb_id")
    purged = repo.delete_tracked_game(user_id, igdb_id)
    return 200, {
        "deleted": True,
        "igdb_id": igdb_id,
        "releases_purged": purged,
    }
