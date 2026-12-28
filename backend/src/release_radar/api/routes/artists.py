"""Handler for `GET /v1/artists` listing Spotify-discovered artists and provider status."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from release_radar.db.repository import ReleaseRadarRepository


def handle_list_artists(
    repo: ReleaseRadarRepository,
    user_id: str,
    query_params: Mapping[str, str],
) -> tuple[int, dict[str, Any]]:
    """Return discovered artists sorted alphabetically with MusicBrainz/Discogs status."""
    inc_inactive = (query_params.get("include_inactive") or "false").lower().strip() in (
        "true",
        "1",
    )
    artists = repo.list_artists(user_id, active_only=not inc_inactive)
    artists.sort(key=lambda a: a.artist_name.lower())
    return 200, {
        "count": len(artists),
        "items": [a.to_api_dict() for a in artists],
    }
