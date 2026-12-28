"""Typed domain models, canonical key helpers, and timeline date bucketing."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Literal

Category = Literal["MUSIC", "TV", "GAMES"]
DatePrecision = Literal["DAY", "MONTH", "YEAR", "TBD"]
ResolutionStatus = Literal["UNCHECKED", "RESOLVED", "NOT_FOUND"]

VALID_CATEGORIES: frozenset[str] = frozenset({"MUSIC", "TV", "GAMES"})
_YEAR_RE = re.compile(r"^\d{4}$")
_MONTH_RE = re.compile(r"^\d{4}-\d{2}$")
_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def make_release_id(category: str, canonical_id: str) -> str:
    """Construct URL-safe release_id (`<CATEGORY>~<canonical_id>`)."""
    return f"{category.upper()}~{canonical_id}"


def parse_release_id(release_id: str) -> tuple[str, str]:
    """Parse `<CATEGORY>~<canonical_id>` into `(category, canonical_id)`."""
    if "~" not in release_id:
        raise ValueError(f"Invalid release_id '{release_id}': missing '~' separator")
    category, canonical_id = release_id.split("~", 1)
    cat = category.upper().strip()
    cid = canonical_id.strip()
    if cat not in VALID_CATEGORIES or not cid:
        raise ValueError(f"Invalid release_id '{release_id}'")
    return cat, cid


def normalize_sort_date(release_date: str, date_precision: str) -> str:
    """Compute the normalized `YYYY-MM-DD` sort key per architecture Section 2.3.

    - DAY   (`YYYY-MM-DD`) -> `YYYY-MM-DD`
    - MONTH (`YYYY-MM`)    -> `YYYY-MM-01`
    - YEAR  (`YYYY`)       -> `YYYY-12-31`
    - TBD                  -> `9999-12-31`
    """
    prec = date_precision.upper()
    raw = (release_date or "").strip()

    if prec == "DAY" and _DAY_RE.match(raw):
        return raw
    if prec == "MONTH":
        if _MONTH_RE.match(raw):
            return f"{raw}-01"
        if _DAY_RE.match(raw):
            return f"{raw[:7]}-01"
    if prec == "YEAR":
        if _YEAR_RE.match(raw):
            return f"{raw}-12-31"
        if len(raw) >= 4 and raw[:4].isdigit():
            return f"{raw[:4]}-12-31"
    return "9999-12-31"


def parse_iso_date_safe(iso_str: str) -> date:
    """Parse a `YYYY-MM-DD` sort_date into `datetime.date`, defaulting to `9999-12-31`."""
    try:
        return date.fromisoformat(iso_str[:10])
    except ValueError:
        return date(9999, 12, 31)


@dataclass
class ArtistRecord:
    """Discovered Spotify artist with cached cross-provider identifiers."""

    spotify_id: str
    artist_name: str
    normalized_name: str
    discovery_sources: list[str] = field(default_factory=list)
    genres: list[str] = field(default_factory=list)
    image_url: str | None = None
    mbid: str | None = None
    mbid_status: ResolutionStatus = "UNCHECKED"
    mbid_checked_at: str | None = None
    discogs_artist_id: str | None = None
    discogs_status: ResolutionStatus = "UNCHECKED"
    discogs_checked_at: str | None = None
    bandcamp_feed_url: str | None = None
    is_active: bool = True
    last_synced_at: str | None = None
    updated_at: str | None = None

    @classmethod
    def from_item(cls, item: dict[str, Any]) -> ArtistRecord:
        return cls(
            spotify_id=str(item["spotify_id"]),
            artist_name=str(item["artist_name"]),
            normalized_name=str(item.get("normalized_name") or item["artist_name"].lower()),
            discovery_sources=list(item.get("discovery_sources") or []),
            genres=list(item.get("genres") or []),
            image_url=item.get("image_url"),
            mbid=item.get("mbid"),
            mbid_status=item.get("mbid_status") or "UNCHECKED",
            mbid_checked_at=item.get("mbid_checked_at"),
            discogs_artist_id=item.get("discogs_artist_id"),
            discogs_status=item.get("discogs_status") or "UNCHECKED",
            discogs_checked_at=item.get("discogs_checked_at"),
            bandcamp_feed_url=item.get("bandcamp_feed_url"),
            is_active=bool(item.get("is_active", True)),
            last_synced_at=item.get("last_synced_at"),
            updated_at=item.get("updated_at"),
        )

    def to_api_dict(self) -> dict[str, Any]:
        return {
            "spotify_id": self.spotify_id,
            "artist_name": self.artist_name,
            "discovery_sources": self.discovery_sources,
            "genres": self.genres,
            "image_url": self.image_url,
            "mbid": self.mbid,
            "mbid_status": self.mbid_status,
            "discogs_artist_id": self.discogs_artist_id,
            "discogs_status": self.discogs_status,
            "is_active": self.is_active,
            "last_synced_at": self.last_synced_at,
        }


@dataclass
class TrackedTvShow:
    """Self-managed tracked TV show backed by TMDB."""

    tmdb_id: int
    title: str
    poster_url: str | None = None
    show_status: str | None = None
    first_air_date: str | None = None
    latest_season_number: int | None = None
    added_at: str | None = None
    last_synced_at: str | None = None

    @classmethod
    def from_item(cls, item: dict[str, Any]) -> TrackedTvShow:
        latest_season = item.get("latest_season_number")
        return cls(
            tmdb_id=int(item["tmdb_id"]),
            title=str(item["title"]),
            poster_url=item.get("poster_url"),
            show_status=item.get("show_status"),
            first_air_date=item.get("first_air_date"),
            latest_season_number=int(latest_season) if latest_season is not None else None,
            added_at=item.get("added_at"),
            last_synced_at=item.get("last_synced_at"),
        )

    def to_api_dict(self) -> dict[str, Any]:
        return {
            "tmdb_id": self.tmdb_id,
            "title": self.title,
            "poster_url": self.poster_url,
            "show_status": self.show_status,
            "first_air_date": self.first_air_date,
            "latest_season_number": self.latest_season_number,
            "added_at": self.added_at,
            "last_synced_at": self.last_synced_at,
        }


@dataclass
class TrackedGame:
    """Self-managed tracked Game backed by IGDB (or manual placeholder entry)."""

    igdb_id: int
    title: str
    cover_url: str | None = None
    platforms: list[str] = field(default_factory=list)
    release_status: str = "TBD"
    release_date: str | None = None
    added_at: str | None = None
    last_synced_at: str | None = None

    @classmethod
    def from_item(cls, item: dict[str, Any]) -> TrackedGame:
        return cls(
            igdb_id=int(item["igdb_id"]),
            title=str(item["title"]),
            cover_url=item.get("cover_url"),
            platforms=list(item.get("platforms") or []),
            release_status=str(item.get("release_status") or "TBD"),
            release_date=item.get("release_date"),
            added_at=item.get("added_at"),
            last_synced_at=item.get("last_synced_at"),
        )

    def to_api_dict(self) -> dict[str, Any]:
        return {
            "igdb_id": self.igdb_id,
            "title": self.title,
            "cover_url": self.cover_url,
            "platforms": self.platforms,
            "release_status": self.release_status,
            "release_date": self.release_date,
            "added_at": self.added_at,
            "last_synced_at": self.last_synced_at,
        }


@dataclass
class CanonicalRelease:
    """Canonical deduplicated release item across Music, TV, or Games."""

    category: Category
    canonical_id: str
    release_subtype: str
    title: str
    subtitle: str
    parent_ref: str
    release_date: str
    date_precision: DatePrecision
    sources: list[str]
    source_refs: dict[str, dict[str, Any]]
    artwork_url: str | None = None
    external_url: str | None = None
    barcode: str | None = None
    sort_date: str = ""
    is_seen: bool = False
    is_dismissed: bool = False
    seen_at: str | None = None
    dismissed_at: str | None = None
    first_detected_at: str | None = None
    updated_at: str | None = None

    def __post_init__(self) -> None:
        if not self.sort_date:
            self.sort_date = normalize_sort_date(self.release_date, self.date_precision)

    @property
    def release_id(self) -> str:
        return make_release_id(self.category, self.canonical_id)

    @property
    def sk(self) -> str:
        return f"RELEASE#{self.category}#{self.canonical_id}"

    @classmethod
    def from_item(cls, item: dict[str, Any]) -> CanonicalRelease:
        release_id = str(item.get("release_id") or "")
        if "~" in release_id:
            category, canonical_id = parse_release_id(release_id)
        else:
            sk_parts = str(item["SK"]).split("#", 2)
            category, canonical_id = sk_parts[1], sk_parts[2]

        return cls(
            category=category,  # type: ignore[arg-type]
            canonical_id=canonical_id,
            release_subtype=str(item.get("release_subtype") or "SINGLE"),
            title=str(item["title"]),
            subtitle=str(item.get("subtitle") or ""),
            parent_ref=str(item.get("parent_ref") or ""),
            release_date=str(item.get("release_date") or "TBD"),
            date_precision=item.get("date_precision") or "TBD",
            sources=list(item.get("sources") or []),
            source_refs=dict(item.get("source_refs") or {}),
            artwork_url=item.get("artwork_url"),
            external_url=item.get("external_url"),
            barcode=item.get("barcode"),
            sort_date=str(
                item.get("sort_date")
                or normalize_sort_date(
                    str(item.get("release_date") or "TBD"),
                    str(item.get("date_precision") or "TBD"),
                )
            ),
            is_seen=bool(item.get("is_seen", False)),
            is_dismissed=bool(item.get("is_dismissed", False)),
            seen_at=item.get("seen_at"),
            dismissed_at=item.get("dismissed_at"),
            first_detected_at=item.get("first_detected_at"),
            updated_at=item.get("updated_at"),
        )

    def to_timeline_card(self, today: date) -> dict[str, Any]:
        source_links: dict[str, str] = {}
        for src in self.sources:
            ref = self.source_refs.get(src)
            if isinstance(ref, dict) and ref.get("url"):
                source_links[src] = str(ref["url"])
        for src, ref in self.source_refs.items():
            if src not in source_links and isinstance(ref, dict) and ref.get("url"):
                source_links[src] = str(ref["url"])

        is_out_today = self.date_precision == "DAY" and self.release_date == today.isoformat()
        return {
            "release_id": self.release_id,
            "category": self.category,
            "release_subtype": self.release_subtype,
            "title": self.title,
            "subtitle": self.subtitle,
            "release_date": self.release_date,
            "date_precision": self.date_precision,
            "is_out_today": is_out_today,
            "artwork_url": self.artwork_url,
            "external_url": self.external_url,
            "sources": self.sources,
            "source_links": source_links,
            "is_seen": self.is_seen,
            "is_dismissed": self.is_dismissed,
        }


def bucket_releases_for_timeline(
    releases: Sequence[CanonicalRelease],
    today: date,
    *,
    include_dismissed: bool = False,
) -> dict[str, list[dict[str, Any]]]:
    """Group canonical releases into the 4 chronological timeline sections.

    Sections (per architecture Section 2.5):
    - `this_week`: `today <= sort_date <= today + 7d` (DAY precision) — Ascending
    - `next_30_days`: `today + 7d < sort_date <= today + 30d` (or current-month MONTH precision) — Ascending
    - `recently_dropped`: `today - 14d <= sort_date < today` — Descending (newest drop first)
    - `later`: `sort_date > today + 30d` or `date_precision in ("YEAR", "TBD")` — Ascending
    """
    floor_day = today - timedelta(days=14)
    week_end = today + timedelta(days=7)
    month_end = today + timedelta(days=30)
    current_ym = today.strftime("%Y-%m")

    this_week: list[CanonicalRelease] = []
    next_30_days: list[CanonicalRelease] = []
    recently_dropped: list[CanonicalRelease] = []
    later: list[CanonicalRelease] = []

    for rel in releases:
        if rel.is_dismissed and not include_dismissed:
            continue

        sort_dt = parse_iso_date_safe(rel.sort_date)

        if rel.date_precision in ("YEAR", "TBD") or sort_dt > month_end:
            if rel.date_precision == "YEAR" and rel.release_date[:4].isdigit():
                if int(rel.release_date[:4]) < floor_day.year:
                    continue
            later.append(rel)
        elif rel.date_precision == "DAY" and today <= sort_dt <= week_end:
            this_week.append(rel)
        elif today <= sort_dt <= month_end or (
            rel.date_precision == "MONTH" and rel.release_date[:7] == current_ym
        ):
            next_30_days.append(rel)
        elif floor_day <= sort_dt < today:
            recently_dropped.append(rel)

    asc_key = lambda r: (r.sort_date, r.title.lower(), r.release_id)  # noqa: E731
    this_week.sort(key=asc_key)
    next_30_days.sort(key=asc_key)
    later.sort(key=asc_key)
    # Recently dropped sorts newest release_date first, then alphabetically by title.
    recently_dropped.sort(
        key=lambda r: (
            -parse_iso_date_safe(r.sort_date).toordinal(),
            r.title.lower(),
            r.release_id,
        )
    )

    return {
        "this_week": [r.to_timeline_card(today) for r in this_week],
        "next_30_days": [r.to_timeline_card(today) for r in next_30_days],
        "recently_dropped": [r.to_timeline_card(today) for r in recently_dropped],
        "later": [r.to_timeline_card(today) for r in later],
    }
