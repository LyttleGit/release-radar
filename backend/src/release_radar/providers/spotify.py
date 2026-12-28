"""Spotify Web API provider for artist discovery and album/single detection."""

from __future__ import annotations

import base64
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

from release_radar.common.http import HttpClient
from release_radar.common.rate_limit import MonotonicRateLimiter
from release_radar.providers.base import (
    ArtistContext,
    RawMusicRelease,
    ReleaseSubtype,
    is_on_or_after_floor,
    normalize_artist_name,
    parse_partial_release_date,
)

SPOTIFY_TOKEN_URL = "https://accounts.spotify.com/api/token"
SPOTIFY_API_BASE = "https://api.spotify.com/v1"
_EP_TITLE_RE = re.compile(r"(?:\s+-\s+ep|\s+\(ep\)|\s+\[ep\]|\s+ep)$", re.IGNORECASE)


@dataclass(frozen=True)
class DiscoveredSpotifyArtist:
    """Artist discovered via Spotify followed artists and/or top artists."""

    spotify_id: str
    name: str
    normalized_name: str
    discovery_sources: list[str]
    genres: list[str]
    image_url: str | None


def classify_spotify_subtype(
    album_type: str,
    title: str,
    total_tracks: int | None,
) -> ReleaseSubtype:
    """Classify Spotify album/single into ALBUM, EP, or SINGLE."""
    atype = (album_type or "").lower()
    if atype == "ep" or _EP_TITLE_RE.search(title.strip()):
        return "EP"
    if atype == "album":
        return "ALBUM"
    if total_tracks is not None and 4 <= total_tracks <= 6:
        return "EP"
    return "SINGLE"


class SpotifyProvider:
    """Handles Spotify OAuth2 token refresh, artist discovery, and release fetching."""

    source_name = "Spotify"

    def __init__(
        self,
        *,
        client_id: str,
        client_secret: str,
        refresh_token: str,
        user_agent: str,
        http_client: HttpClient | None = None,
        on_refresh_token_rotated: Callable[[str], None] | None = None,
        max_following_pages: int = 20,
    ) -> None:
        self._client_id = client_id
        self._client_secret = client_secret
        self._refresh_token = refresh_token
        self._on_refresh_token_rotated = on_refresh_token_rotated
        self._max_following_pages = max_following_pages
        self._http = http_client or HttpClient(
            user_agent=user_agent,
            rate_limiter=MonotonicRateLimiter(0.10),
        )
        self._access_token: str | None = None
        self._known_titles_by_artist: dict[str, tuple[str, ...]] = {}

    def authenticate(self) -> str:
        """Exchange OAuth2 refresh_token for a fresh Bearer access_token."""
        if self._access_token:
            return self._access_token

        basic_creds = base64.b64encode(
            f"{self._client_id}:{self._client_secret}".encode()
        ).decode("ascii")
        resp = self._http.request(
            "POST",
            SPOTIFY_TOKEN_URL,
            headers={"Authorization": f"Basic {basic_creds}"},
            form_body={
                "grant_type": "refresh_token",
                "refresh_token": self._refresh_token,
            },
        )
        payload = resp.json() or {}
        token = payload.get("access_token")
        if not token:
            raise RuntimeError("Spotify token endpoint did not return an access_token")

        rotated = payload.get("refresh_token")
        if rotated and rotated != self._refresh_token:
            self._refresh_token = str(rotated)
            if self._on_refresh_token_rotated is not None:
                self._on_refresh_token_rotated(self._refresh_token)

        self._access_token = str(token)
        return self._access_token

    def _auth_headers(self) -> dict[str, str]:
        token = self.authenticate()
        return {"Authorization": f"Bearer {token}"}

    def discover_favourite_artists(self) -> list[DiscoveredSpotifyArtist]:
        """Union followed artists and short/medium-term top artists from Spotify."""
        headers = self._auth_headers()
        by_id: dict[str, dict[str, Any]] = {}

        def _record_artist(raw: dict[str, Any], source_tag: str) -> None:
            sid = str(raw.get("id") or "").strip()
            name = str(raw.get("name") or "").strip()
            if not sid or not name:
                return
            images = raw.get("images") or []
            img_url = images[0].get("url") if images and isinstance(images[0], dict) else None
            entry = by_id.setdefault(
                sid,
                {
                    "spotify_id": sid,
                    "name": name,
                    "normalized_name": normalize_artist_name(name),
                    "sources": [],
                    "genres": list(raw.get("genres") or []),
                    "image_url": img_url,
                },
            )
            if source_tag not in entry["sources"]:
                entry["sources"].append(source_tag)
            if not entry["genres"] and raw.get("genres"):
                entry["genres"] = list(raw["genres"])
            if not entry["image_url"] and img_url:
                entry["image_url"] = img_url

        # 1. GET /v1/me/following?type=artist&limit=50 (cursor-paginated)
        after_cursor: str | None = None
        for _ in range(self._max_following_pages):
            params: dict[str, Any] = {"type": "artist", "limit": 50}
            if after_cursor:
                params["after"] = after_cursor
            resp = self._http.request(
                "GET",
                f"{SPOTIFY_API_BASE}/me/following",
                params=params,
                headers=headers,
            )
            artists_block = (resp.json() or {}).get("artists") or {}
            for item in artists_block.get("items") or []:
                if isinstance(item, dict):
                    _record_artist(item, "following")
            cursors = artists_block.get("cursors") or {}
            after_cursor = cursors.get("after")
            if not after_cursor or not artists_block.get("next"):
                break

        # 2. GET /v1/me/top/artists (short_term + medium_term)
        for time_range, tag in (
            ("short_term", "top_short_term"),
            ("medium_term", "top_medium_term"),
        ):
            resp = self._http.request(
                "GET",
                f"{SPOTIFY_API_BASE}/me/top/artists",
                params={"time_range": time_range, "limit": 50},
                headers=headers,
            )
            for item in (resp.json() or {}).get("items") or []:
                if isinstance(item, dict):
                    _record_artist(item, tag)

        return [
            DiscoveredSpotifyArtist(
                spotify_id=data["spotify_id"],
                name=data["name"],
                normalized_name=data["normalized_name"],
                discovery_sources=data["sources"],
                genres=data["genres"],
                image_url=data["image_url"],
            )
            for data in by_id.values()
        ]

    def resolve_artist_id(self, artist: ArtistContext) -> str | None:
        return artist.spotify_id

    def get_known_titles(self, spotify_artist_id: str) -> tuple[str, ...]:
        """Return up to 4 known release titles seen during Spotify album fetching."""
        return self._known_titles_by_artist.get(spotify_artist_id, ())

    def fetch_recent_and_upcoming(
        self,
        artist: ArtistContext,
        provider_artist_id: str,
        lookback_floor: date,
    ) -> list[RawMusicRelease]:
        """Fetch albums and singles/EPs for an artist via GET /v1/artists/{id}/albums."""
        headers = self._auth_headers()
        resp = self._http.request(
            "GET",
            f"{SPOTIFY_API_BASE}/artists/{provider_artist_id}/albums",
            params={"include_groups": "album,single", "limit": 20},
            headers=headers,
        )
        items = (resp.json() or {}).get("items") or []
        known_titles: list[str] = []
        releases: list[RawMusicRelease] = []

        for raw in items:
            if not isinstance(raw, dict):
                continue
            album_group = str(raw.get("album_group") or raw.get("album_type") or "").lower()
            if album_group in ("appears_on", "compilation"):
                continue

            album_artists = raw.get("artists") or []
            artist_ids = {
                str(a.get("id")) for a in album_artists if isinstance(a, dict) and a.get("id")
            }
            if artist_ids and provider_artist_id not in artist_ids:
                continue

            raw_title = str(raw.get("name") or "").strip()
            album_id = str(raw.get("id") or "").strip()
            if not raw_title or not album_id:
                continue

            if len(known_titles) < 4 and raw_title not in known_titles:
                known_titles.append(raw_title)

            rel_date, precision = parse_partial_release_date(raw.get("release_date"))
            if not is_on_or_after_floor(rel_date, precision, lookback_floor):
                continue

            images = raw.get("images") or []
            artwork_url = (
                images[0].get("url") if images and isinstance(images[0], dict) else None
            )
            ext_urls = raw.get("external_urls") or {}
            external_url = str(
                ext_urls.get("spotify") or f"https://open.spotify.com/album/{album_id}"
            )
            ext_ids = raw.get("external_ids") or {}
            barcode = ext_ids.get("upc") or ext_ids.get("ean")

            total_tracks_raw = raw.get("total_tracks")
            total_tracks = int(total_tracks_raw) if isinstance(total_tracks_raw, int) else None
            subtype = classify_spotify_subtype(
                str(raw.get("album_type") or ""),
                raw_title,
                total_tracks,
            )

            releases.append(
                RawMusicRelease(
                    source_name=self.source_name,
                    source_release_id=album_id,
                    parent_spotify_artist_id=artist.spotify_id,
                    artist_display_name=artist.name,
                    raw_title=raw_title,
                    release_subtype=subtype,
                    release_date=rel_date,
                    date_precision=precision,
                    external_url=external_url,
                    artwork_url=artwork_url,
                    barcode=str(barcode) if barcode else None,
                )
            )

        if known_titles:
            self._known_titles_by_artist[provider_artist_id] = tuple(known_titles)
        return releases
