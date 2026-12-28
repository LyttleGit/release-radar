"""MusicBrainz API provider enforcing strict 1 req/sec rate limit and custom User-Agent."""

from __future__ import annotations

from datetime import date
from typing import Any

from release_radar.common.http import HttpClient
from release_radar.common.rate_limit import MonotonicRateLimiter
from release_radar.providers.base import (
    ArtistContext,
    RawMusicRelease,
    ReleaseSubtype,
    has_electronic_affinity,
    is_on_or_after_floor,
    normalize_artist_name,
    parse_partial_release_date,
)

MUSICBRAINZ_API_BASE = "https://musicbrainz.org/ws/2"
COVER_ART_ARCHIVE_BASE = "https://coverartarchive.org/release-group"

EXCLUDED_SECONDARY_TYPES: frozenset[str] = frozenset(
    {
        "Compilation",
        "Interview",
        "Spokenword",
        "Audiobook",
        "Audio drama",
        "Mixtape/Street",
        "DJ-mix",
    }
)


def _normalize_title_token(title: str) -> str:
    return normalize_artist_name(title)


def _classify_mb_subtype(
    primary_type: str,
    secondary_types: list[str],
) -> ReleaseSubtype | None:
    ptype = (primary_type or "").strip()
    if ptype not in ("Album", "EP", "Single"):
        return None
    for sec in secondary_types:
        if sec in EXCLUDED_SECONDARY_TYPES:
            return None
    if ptype == "EP" or "EP" in secondary_types:
        return "EP"
    if ptype == "Album":
        return "ALBUM"
    return "SINGLE"


class MusicBrainzProvider:
    """Resolves artist MBIDs and queries release-groups at `<= 1 req/sec`."""

    source_name = "MusicBrainz"

    def __init__(
        self,
        *,
        user_agent: str,
        http_client: HttpClient | None = None,
        min_interval_seconds: float = 1.10,
    ) -> None:
        if not user_agent or not user_agent.strip():
            raise ValueError("MusicBrainz requires a descriptive custom User-Agent string")
        self._http = http_client or HttpClient(
            user_agent=user_agent.strip(),
            rate_limiter=MonotonicRateLimiter(min_interval_seconds),
        )
        # Per-run cache so homonym release-group probes aren't re-requested immediately.
        self._prefetched_artist_payloads: dict[str, dict[str, Any]] = {}

    def resolve_artist_id(self, artist: ArtistContext) -> str | None:
        """Resolve a Spotify artist to a MusicBrainz MBID with homonym scoring."""
        cached_id = artist.provider_ids.get(self.source_name)
        if cached_id:
            return cached_id

        escaped_name = artist.name.replace('"', '\\"')
        resp = self._http.request(
            "GET",
            f"{MUSICBRAINZ_API_BASE}/artist/",
            params={"query": f'artist:"{escaped_name}"', "fmt": "json", "limit": 10},
        )
        candidates = (resp.json() or {}).get("artists") or []
        target_norm = artist.normalized_name or normalize_artist_name(artist.name)
        artist_genres_lower = {g.lower() for g in artist.genres}

        scored: list[tuple[int, str]] = []
        for cand in candidates:
            if not isinstance(cand, dict):
                continue
            mbid = str(cand.get("id") or "").strip()
            cand_name = str(cand.get("name") or "").strip()
            if not mbid or not cand_name:
                continue

            names_to_check = [normalize_artist_name(cand_name)]
            for alias in cand.get("aliases") or []:
                if isinstance(alias, dict) and alias.get("name"):
                    names_to_check.append(normalize_artist_name(str(alias["name"])))

            if target_norm not in names_to_check:
                continue

            score = 50
            tag_names = [
                str(t.get("name"))
                for t in (cand.get("tags") or [])
                if isinstance(t, dict) and t.get("name")
            ]
            disambig = str(cand.get("disambiguation") or "")
            fragments = [*tag_names, disambig]

            if has_electronic_affinity(fragments):
                score += 25
            if artist_genres_lower and any(
                t.lower() in artist_genres_lower for t in tag_names
            ):
                score += 15

            scored.append((score, mbid))

        if not scored:
            return None

        scored.sort(key=lambda pair: pair[0], reverse=True)

        # Homonym tie-breaker: cross-check known Spotify release titles against top candidates.
        known_norms = {
            _normalize_title_token(t) for t in artist.known_album_titles if t.strip()
        }
        if len(scored) > 1 and known_norms:
            enriched: list[tuple[int, str]] = []
            for idx, (base_score, mbid) in enumerate(scored[:3]):
                payload = self._fetch_artist_release_groups(mbid)
                rg_titles = {
                    _normalize_title_token(str(rg.get("title") or ""))
                    for rg in (payload.get("release-groups") or [])
                    if isinstance(rg, dict) and rg.get("title")
                }
                if known_norms & rg_titles:
                    base_score += 40
                enriched.append((base_score - idx, mbid))
            enriched.extend(scored[3:])
            enriched.sort(key=lambda pair: pair[0], reverse=True)
            scored = enriched

        best_score, best_mbid = scored[0]
        return best_mbid if best_score >= 50 else None

    def _fetch_artist_release_groups(self, mbid: str) -> dict[str, Any]:
        if mbid in self._prefetched_artist_payloads:
            return self._prefetched_artist_payloads[mbid]
        resp = self._http.request(
            "GET",
            f"{MUSICBRAINZ_API_BASE}/artist/{mbid}",
            params={"inc": "release-groups", "fmt": "json"},
        )
        payload = resp.json() or {}
        self._prefetched_artist_payloads[mbid] = payload
        return payload

    def fetch_recent_and_upcoming(
        self,
        artist: ArtistContext,
        provider_artist_id: str,
        lookback_floor: date,
    ) -> list[RawMusicRelease]:
        """Fetch release-groups for a resolved MusicBrainz artist MBID."""
        payload = self._fetch_artist_release_groups(provider_artist_id)
        # Release memory once consumed.
        self._prefetched_artist_payloads.pop(provider_artist_id, None)

        releases: list[RawMusicRelease] = []
        for rg in payload.get("release-groups") or []:
            if not isinstance(rg, dict):
                continue
            rg_id = str(rg.get("id") or "").strip()
            raw_title = str(rg.get("title") or "").strip()
            if not rg_id or not raw_title:
                continue

            primary_type = str(rg.get("primary-type") or "")
            secondary_types = [str(s) for s in (rg.get("secondary-types") or []) if s]
            subtype = _classify_mb_subtype(primary_type, secondary_types)
            if subtype is None:
                continue

            rel_date, precision = parse_partial_release_date(rg.get("first-release-date"))
            if not is_on_or_after_floor(rel_date, precision, lookback_floor):
                continue

            releases.append(
                RawMusicRelease(
                    source_name=self.source_name,
                    source_release_id=rg_id,
                    parent_spotify_artist_id=artist.spotify_id,
                    artist_display_name=artist.name,
                    raw_title=raw_title,
                    release_subtype=subtype,
                    release_date=rel_date,
                    date_precision=precision,
                    external_url=f"https://musicbrainz.org/release-group/{rg_id}",
                    artwork_url=f"{COVER_ART_ARCHIVE_BASE}/{rg_id}/front-500",
                    barcode=None,
                )
            )

        return releases
