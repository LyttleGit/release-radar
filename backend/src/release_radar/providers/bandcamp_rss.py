"""Extensible Bandcamp RSS MusicReleaseProvider implementation (ready for feed URLs)."""

from __future__ import annotations

import email.utils
import xml.etree.ElementTree as ET
from datetime import UTC, date

from release_radar.common.http import HttpClient
from release_radar.common.rate_limit import MonotonicRateLimiter
from release_radar.providers.base import (
    ArtistContext,
    RawMusicRelease,
    is_on_or_after_floor,
)


class BandcampRssProvider:
    """Optional Bandcamp RSS feed provider implementing `MusicReleaseProvider`.

    Demonstrates the pluggable music provider boundary: registering an artist's
    `bandcamp_feed_url` under `artist.provider_ids["Bandcamp"]` emits `Bandcamp`
    source badges and merges cleanly with Spotify/MusicBrainz/Discogs cards.
    """

    source_name = "Bandcamp"

    def __init__(
        self,
        *,
        user_agent: str,
        http_client: HttpClient | None = None,
    ) -> None:
        self._http = http_client or HttpClient(
            user_agent=user_agent,
            rate_limiter=MonotonicRateLimiter(0.50),
        )

    def resolve_artist_id(self, artist: ArtistContext) -> str | None:
        feed_url = artist.provider_ids.get(self.source_name)
        return feed_url if feed_url and feed_url.startswith("https://") else None

    def fetch_recent_and_upcoming(
        self,
        artist: ArtistContext,
        provider_artist_id: str,
        lookback_floor: date,
    ) -> list[RawMusicRelease]:
        resp = self._http.request(
            "GET",
            provider_artist_id,
            headers={"Accept": "application/rss+xml, application/xml, text/xml"},
        )
        return parse_bandcamp_rss_xml(
            resp.text(),
            artist=artist,
            lookback_floor=lookback_floor,
        )


def parse_bandcamp_rss_xml(
    xml_text: str,
    *,
    artist: ArtistContext,
    lookback_floor: date,
) -> list[RawMusicRelease]:
    """Parse RSS 2.0 `<item>` nodes into `RawMusicRelease` items."""
    root = ET.fromstring(xml_text)  # noqa: S314
    releases: list[RawMusicRelease] = []

    for item in root.findall(".//item"):
        raw_title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        guid = (item.findtext("guid") or link).strip()
        pub_date_raw = (item.findtext("pubDate") or "").strip()
        if not raw_title or not link:
            continue

        # Bandcamp RSS titles often look like "Artist - Release Title"
        prefix = f"{artist.name} - "
        if raw_title.lower().startswith(prefix.lower()):
            raw_title = raw_title[len(prefix) :].strip()

        rel_date = "TBD"
        precision = "TBD"
        if pub_date_raw:
            try:
                dt = email.utils.parsedate_to_datetime(pub_date_raw)
                if dt.tzinfo is not None:
                    dt = dt.astimezone(UTC)
                rel_date = dt.date().isoformat()
                precision = "DAY"
            except (TypeError, ValueError):
                pass

        if not is_on_or_after_floor(rel_date, precision, lookback_floor):  # type: ignore[arg-type]
            continue

        releases.append(
            RawMusicRelease(
                source_name="Bandcamp",
                source_release_id=guid,
                parent_spotify_artist_id=artist.spotify_id,
                artist_display_name=artist.name,
                raw_title=raw_title,
                release_subtype="EP" if " ep" in raw_title.lower() else "SINGLE",
                release_date=rel_date,
                date_precision=precision,  # type: ignore[arg-type]
                external_url=link,
                artwork_url=None,
                barcode=None,
            )
        )
    return releases
