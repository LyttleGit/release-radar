"""Discogs API provider enforcing 60 req/min rate limit, adaptive headers, and User-Agent."""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from release_radar.common.http import HttpClient
from release_radar.common.rate_limit import MonotonicRateLimiter
from release_radar.providers.base import (
    ArtistContext,
    DatePrecision,
    RawMusicRelease,
    ReleaseSubtype,
    is_on_or_after_floor,
    normalize_artist_name,
)

DISCOGS_API_BASE = "https://api.discogs.com"
_EP_WORD_RE = re.compile(r"\bep\b", re.IGNORECASE)
_SINGLE_WORD_RE = re.compile(r"\b(?:single|12\"|7\"|10\"|maxi-single)\b", re.IGNORECASE)


def _classify_discogs_subtype(format_str: str, title: str) -> ReleaseSubtype:
    combined = f"{format_str} {title}"
    if _EP_WORD_RE.search(combined):
        return "EP"
    if _SINGLE_WORD_RE.search(format_str):
        return "SINGLE"
    return "ALBUM"


class DiscogsProvider:
    """Resolves Discogs artist IDs and fetches releases via Personal Access Token."""

    source_name = "Discogs"

    def __init__(
        self,
        *,
        personal_access_token: str,
        user_agent: str,
        http_client: HttpClient | None = None,
        min_interval_seconds: float = 1.05,
        low_quota_threshold: int = 8,
        low_quota_interval_seconds: float = 2.00,
    ) -> None:
        if not personal_access_token or not personal_access_token.strip():
            raise ValueError("Discogs personal_access_token is required")
        if not user_agent or not user_agent.strip():
            raise ValueError("Discogs requires a unique User-Agent string")

        self._token = personal_access_token.strip()
        self._low_quota_threshold = low_quota_threshold
        self._low_quota_interval = low_quota_interval_seconds
        self._limiter = (
            http_client.rate_limiter
            if http_client is not None and http_client.rate_limiter is not None
            else MonotonicRateLimiter(min_interval_seconds)
        )
        self._http = http_client or HttpClient(
            user_agent=user_agent.strip(),
            rate_limiter=self._limiter,
        )
        self._prefetched_releases: dict[str, dict[str, Any]] = {}

    def _auth_headers(self) -> dict[str, str]:
        return {"Authorization": f"Discogs token={self._token}"}

    def _inspect_ratelimit_headers(self, headers: dict[str, str]) -> None:
        if self._limiter is None:
            return
        for key, val in headers.items():
            if key.lower() == "x-discogs-ratelimit-remaining":
                try:
                    remaining = int(val.strip())
                except ValueError:
                    return
                if remaining < self._low_quota_threshold:
                    self._limiter.set_adaptive_interval(self._low_quota_interval)
                else:
                    self._limiter.reset_interval()
                return

    def resolve_artist_id(self, artist: ArtistContext) -> str | None:
        """Resolve a Spotify artist to a Discogs numeric artist ID."""
        cached_id = artist.provider_ids.get(self.source_name)
        if cached_id:
            return cached_id

        resp = self._http.request(
            "GET",
            f"{DISCOGS_API_BASE}/database/search",
            params={"q": artist.name, "type": "artist", "per_page": 10},
            headers=self._auth_headers(),
            on_response_headers=self._inspect_ratelimit_headers,
        )
        results = (resp.json() or {}).get("results") or []
        target_norm = artist.normalized_name or normalize_artist_name(artist.name)

        exact_candidates: list[str] = []
        for item in results:
            if not isinstance(item, dict):
                continue
            cand_id = item.get("id")
            cand_title = str(item.get("title") or "").strip()
            if cand_id is None or not cand_title:
                continue
            cand_norm = normalize_artist_name(cand_title, strip_discogs_suffix=True)
            if cand_norm == target_norm:
                exact_candidates.append(str(cand_id))

        if not exact_candidates:
            return None

        if len(exact_candidates) == 1 or not artist.known_album_titles:
            return exact_candidates[0]

        known_norms = {
            normalize_artist_name(t) for t in artist.known_album_titles if t.strip()
        }
        best_id = exact_candidates[0]
        best_score = 50

        for idx, cand_id in enumerate(exact_candidates[:3]):
            payload = self._fetch_artist_releases_page(cand_id)
            rel_titles = {
                normalize_artist_name(str(r.get("title") or ""))
                for r in (payload.get("releases") or [])
                if isinstance(r, dict) and r.get("title")
            }
            score = 50 - idx + (40 if (known_norms & rel_titles) else 0)
            if score > best_score:
                best_score = score
                best_id = cand_id

        return best_id

    def _fetch_artist_releases_page(self, discogs_artist_id: str) -> dict[str, Any]:
        if discogs_artist_id in self._prefetched_releases:
            return self._prefetched_releases[discogs_artist_id]
        resp = self._http.request(
            "GET",
            f"{DISCOGS_API_BASE}/artists/{discogs_artist_id}/releases",
            params={"sort": "year", "sort_order": "desc", "per_page": 25},
            headers=self._auth_headers(),
            on_response_headers=self._inspect_ratelimit_headers,
        )
        payload = resp.json() or {}
        self._prefetched_releases[discogs_artist_id] = payload
        return payload

    def fetch_recent_and_upcoming(
        self,
        artist: ArtistContext,
        provider_artist_id: str,
        lookback_floor: date,
    ) -> list[RawMusicRelease]:
        """Fetch recent/upcoming main releases for a Discogs artist."""
        payload = self._fetch_artist_releases_page(provider_artist_id)
        self._prefetched_releases.pop(provider_artist_id, None)

        releases: list[RawMusicRelease] = []
        for raw in payload.get("releases") or []:
            if not isinstance(raw, dict):
                continue
            role = str(raw.get("role") or "Main").strip()
            if role.lower() != "main":
                continue

            rel_id = raw.get("id")
            raw_title = str(raw.get("title") or "").strip()
            if rel_id is None or not raw_title:
                continue

            year_val = raw.get("year")
            rel_date: str
            precision: DatePrecision
            if isinstance(year_val, int) and 1900 <= year_val <= 2100:
                rel_date = f"{year_val:04d}"
                precision = "YEAR"
            elif isinstance(year_val, str) and len(year_val) == 4 and year_val.isdigit():
                rel_date = year_val
                precision = "YEAR"
            else:
                # Discogs white-labels/promos occasionally omit year until street date;
                # skip undated back-catalogue items unless status explicitly marks upcoming.
                continue

            if not is_on_or_after_floor(rel_date, precision, lookback_floor):
                continue

            rel_type = str(raw.get("type") or "release").lower()
            url_kind = "master" if rel_type == "master" else "release"
            external_url = f"https://www.discogs.com/{url_kind}/{rel_id}"

            thumb = raw.get("thumb") or raw.get("cover_image")
            artwork_url = (
                str(thumb)
                if isinstance(thumb, str) and thumb.startswith("https://")
                else None
            )
            format_str = str(raw.get("format") or "")
            subtype = _classify_discogs_subtype(format_str, raw_title)

            releases.append(
                RawMusicRelease(
                    source_name=self.source_name,
                    source_release_id=str(rel_id),
                    parent_spotify_artist_id=artist.spotify_id,
                    artist_display_name=artist.name,
                    raw_title=raw_title,
                    release_subtype=subtype,
                    release_date=rel_date,
                    date_precision=precision,
                    external_url=external_url,
                    artwork_url=artwork_url,
                    barcode=None,
                )
            )

        return releases
