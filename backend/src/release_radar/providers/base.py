"""Pluggable MusicReleaseProvider interface and shared normalization helpers."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from typing import Literal, Protocol, runtime_checkable

ReleaseSubtype = Literal["ALBUM", "EP", "SINGLE"]
DatePrecision = Literal["DAY", "MONTH", "YEAR", "TBD"]

_DISCOGS_HOMONYM_RE = re.compile(r"\s*\(\d+\)\s*$")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")

ELECTRONIC_AFFINITY_KEYWORDS: frozenset[str] = frozenset(
    {
        "electronic",
        "electronica",
        "techno",
        "house",
        "deep house",
        "progressive house",
        "electro",
        "uk garage",
        "garage",
        "breakbeat",
        "breaks",
        "jungle",
        "drum and bass",
        "dnb",
        "dubstep",
        "ambient",
        "idm",
        "trance",
        "club",
        "dance",
        "dj",
        "producer",
        "downtempo",
        "acid",
        "minimal",
        "synth",
    }
)


def strip_diacritics(text: str) -> str:
    """Apply NFKD normalization and strip combining diacritical marks."""
    normalized = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in normalized if not unicodedata.combining(ch))


def normalize_artist_name(name: str, *, strip_discogs_suffix: bool = False) -> str:
    """Normalize an artist display name for cross-provider matching."""
    cleaned = name.strip()
    if strip_discogs_suffix:
        cleaned = _DISCOGS_HOMONYM_RE.sub("", cleaned)
    ascii_folded = strip_diacritics(cleaned).lower()
    ascii_folded = ascii_folded.replace("&", " and ")
    return _NON_ALNUM_RE.sub(" ", ascii_folded).strip()


def has_electronic_affinity(text_fragments: list[str]) -> bool:
    """Return True if any tag/disambiguation fragment matches electronic music genres."""
    combined = " ".join(f.lower() for f in text_fragments if f)
    if not combined:
        return False
    return any(kw in combined for kw in ELECTRONIC_AFFINITY_KEYWORDS)


def parse_partial_release_date(raw_date: str | None) -> tuple[str, DatePrecision]:
    """Normalize a provider date string into `(release_date, date_precision)`."""
    if not raw_date:
        return ("TBD", "TBD")
    cleaned = raw_date.strip()
    if len(cleaned) >= 10 and cleaned[:4].isdigit() and cleaned[4] == "-" and cleaned[7] == "-":
        iso_day = cleaned[:10]
        try:
            date.fromisoformat(iso_day)
            return (iso_day, "DAY")
        except ValueError:
            pass
    if len(cleaned) >= 7 and cleaned[:4].isdigit() and cleaned[4] == "-" and cleaned[5:7].isdigit():
        month_num = int(cleaned[5:7])
        if 1 <= month_num <= 12:
            return (cleaned[:7], "MONTH")
    if len(cleaned) >= 4 and cleaned[:4].isdigit():
        year_num = int(cleaned[:4])
        if 1900 <= year_num <= 2100:
            return (cleaned[:4], "YEAR")
    return ("TBD", "TBD")


def is_on_or_after_floor(
    release_date: str,
    date_precision: DatePrecision,
    lookback_floor: date,
) -> bool:
    """Return True if a release date is upcoming or within the recent lookback window."""
    if date_precision == "TBD":
        return True
    if date_precision == "DAY":
        try:
            return date.fromisoformat(release_date[:10]) >= lookback_floor
        except ValueError:
            return False
    if date_precision == "MONTH":
        try:
            year, month = int(release_date[:4]), int(release_date[5:7])
            return (year, month) >= (lookback_floor.year, lookback_floor.month)
        except (ValueError, IndexError):
            return False
    if date_precision == "YEAR":
        return release_date[:4].isdigit() and int(release_date[:4]) >= lookback_floor.year
    return False


@dataclass(frozen=True)
class ArtistContext:
    """Artist metadata passed into every MusicReleaseProvider."""

    spotify_id: str
    name: str
    normalized_name: str
    genres: list[str] = field(default_factory=list)
    provider_ids: dict[str, str] = field(default_factory=dict)
    known_album_titles: tuple[str, ...] = ()


@dataclass(frozen=True)
class RawMusicRelease:
    """Raw music release emitted by an individual provider prior to deduplication."""

    source_name: str
    source_release_id: str
    parent_spotify_artist_id: str
    artist_display_name: str
    raw_title: str
    release_subtype: ReleaseSubtype
    release_date: str
    date_precision: DatePrecision
    external_url: str
    artwork_url: str | None = None
    barcode: str | None = None


@runtime_checkable
class MusicReleaseProvider(Protocol):
    """Uniform protocol implemented by Spotify, MusicBrainz, Discogs, Bandcamp, etc."""

    source_name: str

    def resolve_artist_id(self, artist: ArtistContext) -> str | None:
        """Resolve and return the provider-specific artist ID (or None if not found)."""
        ...

    def fetch_recent_and_upcoming(
        self,
        artist: ArtistContext,
        provider_artist_id: str,
        lookback_floor: date,
    ) -> list[RawMusicRelease]:
        """Return releases with release_date >= lookback_floor or upcoming."""
        ...
