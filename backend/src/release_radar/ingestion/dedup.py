"""3-Stage multi-source music release deduplication engine.

Merges identical releases across Spotify, MusicBrainz, Discogs, and future
providers (e.g. Bandcamp RSS) per `docs/architecture.md` Section 4.3.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date

from release_radar.db.models import CanonicalRelease, DatePrecision
from release_radar.providers.base import RawMusicRelease, ReleaseSubtype, strip_diacritics

CANONICAL_SOURCE_ORDER: tuple[str, ...] = (
    "Spotify",
    "MusicBrainz",
    "Discogs",
    "Bandcamp",
)

PRECISION_RANK: dict[str, int] = {
    "DAY": 4,
    "MONTH": 3,
    "YEAR": 2,
    "TBD": 1,
}

DATE_SOURCE_PRECEDENCE: dict[str, int] = {
    "Spotify": 4,
    "MusicBrainz": 3,
    "Bandcamp": 2,
    "Discogs": 1,
}

TITLE_SOURCE_PRECEDENCE: dict[str, int] = {
    "MusicBrainz": 4,
    "Spotify": 3,
    "Bandcamp": 2,
    "Discogs": 1,
}

ARTWORK_SOURCE_PRECEDENCE: dict[str, int] = {
    "Spotify": 4,
    "Bandcamp": 3,
    "Discogs": 2,
    "MusicBrainz": 1,
}

URL_SOURCE_PRECEDENCE: dict[str, int] = {
    "Spotify": 4,
    "Bandcamp": 3,
    "Discogs": 2,
    "MusicBrainz": 1,
}

# Variant tokens that MUST stay distinct (e.g. "Subsurface EP" vs "Subsurface (Remixes)").
PRESERVED_VARIANT_TOKENS: frozenset[str] = frozenset(
    {
        "remix",
        "remixes",
        "rmx",
        "vip",
        "dub",
        "live",
        "instrumental",
        "instrumentals",
        "acoustic",
        "acapella",
    }
)

_FEAT_PAREN_RE = re.compile(
    r"\s*[\(\[]\s*(?:feat\.?|ft\.?|featuring)\s+[^\)\]]+[\)\]]",
    re.IGNORECASE,
)
_FEAT_TRAILING_RE = re.compile(
    r"\s+(?:feat\.?|ft\.?|featuring)\s+.+$",
    re.IGNORECASE,
)

# Noise format/edition suffixes stripped during Stage 1 normalization.
_NOISE_SUFFIX_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\s*-\s*(?:single|ep)\s*$", re.IGNORECASE),
    re.compile(r"\s*[\(\[]\s*(?:single|ep)\s*[\)\]]\s*$", re.IGNORECASE),
    re.compile(r"\s+ep\s*$", re.IGNORECASE),
    re.compile(r"\s*[\(\[]\s*original\s+mix\s*[\)\]]\s*$", re.IGNORECASE),
    re.compile(r"\s*-\s*original\s+mix\s*$", re.IGNORECASE),
    re.compile(r"\s*[\(\[]\s*album\s+version\s*[\)\]]\s*$", re.IGNORECASE),
    re.compile(r"\s*[\(\[]\s*deluxe(?:\s+edition)?\s*[\)\]]\s*$", re.IGNORECASE),
    re.compile(r"\s*-\s*deluxe(?:\s+edition)?\s*$", re.IGNORECASE),
    re.compile(r"\s*[\(\[]\s*remastered(?:\s+\d{4})?\s*[\)\]]\s*$", re.IGNORECASE),
    re.compile(r"\s*-\s*\d{4}\s+remaster(?:ed)?\s*$", re.IGNORECASE),
)

_DISPLAY_SUFFIX_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\s+-\s+(?:Single|EP)\s*$", re.IGNORECASE),
    re.compile(r"\s+[\(\[](?:Single|EP)[\)\]]\s*$", re.IGNORECASE),
)

_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def clean_display_title(raw_title: str) -> str:
    """Clean provider format noise (e.g. 'Subsurface - Single' -> 'Subsurface') for UI display."""
    cleaned = raw_title.strip()
    for pat in _DISPLAY_SUFFIX_PATTERNS:
        candidate = pat.sub("", cleaned).strip()
        if candidate:
            cleaned = candidate
    return cleaned


def normalize_base_title(raw_title: str) -> str:
    """Stage 1: Normalize a release title to its canonical base slug while preserving remix tokens."""
    text = strip_diacritics(raw_title).strip()
    text = _FEAT_PAREN_RE.sub("", text)
    text = _FEAT_TRAILING_RE.sub("", text)

    # Apply suffix stripping repeatedly when multiple noise suffixes stack.
    changed = True
    while changed:
        changed = False
        for pat in _NOISE_SUFFIX_PATTERNS:
            next_text = pat.sub("", text).strip()
            if next_text and next_text != text:
                text = next_text
                changed = True

    lowered = text.lower().replace("&", " and ")
    slug = _NON_ALNUM_RE.sub(" ", lowered).strip()
    return slug or _NON_ALNUM_RE.sub(" ", strip_diacritics(raw_title).lower()).strip()


def extract_variant_tokens(normalized_title: str) -> frozenset[str]:
    """Extract preserved remix/live/VIP variant tokens from a normalized title."""
    tokens = set(normalized_title.split())
    # Keep remix/instrumental/VIP/live editions distinct from original releases.
    return frozenset(tokens & PRESERVED_VARIANT_TOKENS)


def normalize_barcode(barcode: str | None) -> str | None:
    """Normalize UPC/EAN barcodes so 12-digit UPC and 13-digit leading-zero EAN match."""
    if not barcode:
        return None
    digits = "".join(ch for ch in barcode.strip() if ch.isalnum())
    if len(digits) < 8:
        return None
    if digits.isdigit():
        stripped = digits.lstrip("0")
        return stripped if len(stripped) >= 8 else digits
    return digits.upper()


def jaro_winkler_similarity(s1: str, s2: str, *, prefix_weight: float = 0.1) -> float:
    """Compute Jaro-Winkler string similarity in `[0.0, 1.0]` using pure stdlib."""
    if s1 == s2:
        return 1.0
    len1, len2 = len(s1), len(s2)
    if len1 == 0 or len2 == 0:
        return 0.0

    match_distance = max(len1, len2) // 2 - 1
    if match_distance < 0:
        match_distance = 0

    s1_matches = [False] * len1
    s2_matches = [False] * len2
    matches = 0

    for i in range(len1):
        start = max(0, i - match_distance)
        end = min(i + match_distance + 1, len2)
        for j in range(start, end):
            if s2_matches[j] or s1[i] != s2[j]:
                continue
            s1_matches[i] = True
            s2_matches[j] = True
            matches += 1
            break

    if matches == 0:
        return 0.0

    transpositions = 0
    k = 0
    for i in range(len1):
        if not s1_matches[i]:
            continue
        while not s2_matches[k]:
            k += 1
        if s1[i] != s2[k]:
            transpositions += 1
        k += 1

    jaro = (
        (matches / len1)
        + (matches / len2)
        + ((matches - transpositions / 2.0) / matches)
    ) / 3.0

    prefix_len = 0
    for ch1, ch2 in zip(s1[:4], s2[:4], strict=False):
        if ch1 == ch2:
            prefix_len += 1
        else:
            break

    return jaro + prefix_len * prefix_weight * (1.0 - jaro)


def _parse_day(rel_date: str) -> date | None:
    try:
        return date.fromisoformat(rel_date[:10])
    except ValueError:
        return None


def _parse_month_first_day(rel_date: str) -> date | None:
    if len(rel_date) >= 7 and rel_date[:4].isdigit() and rel_date[5:7].isdigit():
        try:
            return date(int(rel_date[:4]), int(rel_date[5:7]), 1)
        except ValueError:
            return None
    return None


def _parse_year(rel_date: str) -> int | None:
    if len(rel_date) >= 4 and rel_date[:4].isdigit():
        return int(rel_date[:4])
    return None


def dates_compatible_for_exact_title(
    date_a: str,
    prec_a: DatePrecision,
    date_b: str,
    prec_b: DatePrecision,
) -> bool:
    """Return True if two release dates fall within the Stage 2 exact-title merge window."""
    if prec_a == "TBD" or prec_b == "TBD":
        return True

    if prec_a == "DAY" and prec_b == "DAY":
        da, db = _parse_day(date_a), _parse_day(date_b)
        if da is not None and db is not None:
            return abs((da - db).days) <= 28

    if prec_a == "YEAR" or prec_b == "YEAR":
        ya, yb = _parse_year(date_a), _parse_year(date_b)
        if ya is None or yb is None:
            return False
        if ya == yb:
            return True
        # Handle Dec/Jan cross-year vinyl promo vs digital release boundary (within ~31 days).
        if abs(ya - yb) == 1:
            day_dt = _parse_day(date_a) if prec_a == "DAY" else _parse_day(date_b)
            year_only = yb if prec_a == "DAY" else ya
            if day_dt is not None:
                if day_dt.year == year_only - 1 and day_dt.month == 12 and day_dt.day >= 1:
                    return True
                if day_dt.year == year_only + 1 and day_dt.month == 1 and day_dt.day <= 31:
                    return True
            month_dt = (
                _parse_month_first_day(date_a)
                if prec_a == "MONTH"
                else _parse_month_first_day(date_b)
            )
            if month_dt is not None:
                if month_dt.year == year_only - 1 and month_dt.month == 12:
                    return True
                if month_dt.year == year_only + 1 and month_dt.month == 1:
                    return True
        return False

    # DAY + MONTH or MONTH + MONTH
    ma = _parse_day(date_a) if prec_a == "DAY" else _parse_month_first_day(date_a)
    mb = _parse_day(date_b) if prec_b == "DAY" else _parse_month_first_day(date_b)
    if ma is not None and mb is not None:
        return abs((ma - mb).days) <= 35
    return False


def _token_subset_fuzzy_match(slug_a: str, slug_b: str) -> bool:
    tokens_a = slug_a.split()
    tokens_b = slug_b.split()
    if min(len(tokens_a), len(tokens_b)) < 2:
        return False
    set_a, set_b = set(tokens_a), set(tokens_b)
    return set_a.issubset(set_b) or set_b.issubset(set_a)


@dataclass
class _PreparedRelease:
    raw: RawMusicRelease
    base_title: str
    variants: frozenset[str]
    barcode: str | None


@dataclass
class _ReleaseCluster:
    members: list[_PreparedRelease] = field(default_factory=list)


def _should_merge(a: _PreparedRelease, b: _PreparedRelease) -> bool:
    if a.raw.parent_spotify_artist_id != b.raw.parent_spotify_artist_id:
        return False

    # Rule 1: Exact non-empty barcode / UPC match
    if a.barcode and b.barcode and a.barcode == b.barcode:
        return True

    # Never collapse a remix/live/VIP edition with an original release via title matching.
    if a.variants != b.variants:
        return False

    # Rule 2: Exact normalized base title + compatible release date window
    if a.base_title == b.base_title and dates_compatible_for_exact_title(
        a.raw.release_date,
        a.raw.date_precision,
        b.raw.release_date,
        b.raw.date_precision,
    ):
        return True

    # Rule 3: High-similarity fuzzy title match + tight 14-day DAY window
    if a.raw.date_precision == "DAY" and b.raw.date_precision == "DAY":
        da, db = _parse_day(a.raw.release_date), _parse_day(b.raw.release_date)
        if da is not None and db is not None and abs((da - db).days) <= 14:
            if len(a.base_title) >= 4 and len(b.base_title) >= 4:
                sim = jaro_winkler_similarity(a.base_title, b.base_title)
                if sim >= 0.92 or _token_subset_fuzzy_match(a.base_title, b.base_title):
                    return True

    return False


def compute_music_canonical_id(
    spotify_artist_id: str,
    canonical_base_title: str,
    release_date: str,
) -> str:
    """Compute deterministic `M_<16_hex>` canonical ID."""
    year_bucket = release_date[:4] if len(release_date) >= 4 and release_date[:4].isdigit() else "TBD"
    digest = hashlib.sha256(
        f"{spotify_artist_id}::{canonical_base_title}::{year_bucket}".encode()
    ).hexdigest()[:16]
    return f"M_{digest}"


def _find_reusable_existing_canonical_id(
    *,
    canonical_base_title: str,
    variants: frozenset[str],
    barcode: str | None,
    release_date: str,
    date_precision: DatePrecision,
    existing_releases: Sequence[CanonicalRelease],
) -> str | None:
    """Reuse existing DynamoDB `canonical_id` on Dec/Jan boundary or TBD->dated upgrades."""
    for existing in existing_releases:
        existing_bc = normalize_barcode(existing.barcode)
        if barcode and existing_bc and barcode == existing_bc:
            return existing.canonical_id

        existing_base = normalize_base_title(existing.title)
        if existing_base != canonical_base_title:
            continue
        if extract_variant_tokens(existing_base) != variants:
            continue

        if dates_compatible_for_exact_title(
            release_date,
            date_precision,
            existing.release_date,
            existing.date_precision,
        ):
            return existing.canonical_id
    return None


def _order_sources(source_names: set[str]) -> list[str]:
    ordered = [s for s in CANONICAL_SOURCE_ORDER if s in source_names]
    extras = sorted(source_names - set(CANONICAL_SOURCE_ORDER))
    return [*ordered, *extras]


def _pick_subtype(subtypes: list[ReleaseSubtype]) -> ReleaseSubtype:
    if "EP" in subtypes:
        return "EP"
    if "ALBUM" in subtypes:
        return "ALBUM"
    return "SINGLE"


def deduplicate_music_releases(
    raw_releases: Sequence[RawMusicRelease],
    *,
    existing_releases_by_artist: dict[str, Sequence[CanonicalRelease]] | None = None,
) -> list[CanonicalRelease]:
    """Run the 3-stage deduplication pipeline across multi-source raw music releases."""
    if not raw_releases:
        return []

    by_artist: dict[str, list[_PreparedRelease]] = {}
    for raw in raw_releases:
        base_title = normalize_base_title(raw.raw_title)
        prepared = _PreparedRelease(
            raw=raw,
            base_title=base_title,
            variants=extract_variant_tokens(base_title),
            barcode=normalize_barcode(raw.barcode),
        )
        by_artist.setdefault(raw.parent_spotify_artist_id, []).append(prepared)

    merged_results: list[CanonicalRelease] = []

    for artist_id, items in by_artist.items():
        # Process highest-precision / primary sources first for deterministic clustering.
        items.sort(
            key=lambda p: (
                -PRECISION_RANK.get(p.raw.date_precision, 0),
                -DATE_SOURCE_PRECEDENCE.get(p.raw.source_name, 0),
                p.base_title,
                p.raw.source_release_id,
            )
        )

        clusters: list[_ReleaseCluster] = []
        for item in items:
            matched_cluster: _ReleaseCluster | None = None
            for cluster in clusters:
                if any(_should_merge(item, member) for member in cluster.members):
                    matched_cluster = cluster
                    break
            if matched_cluster is not None:
                matched_cluster.members.append(item)
            else:
                clusters.append(_ReleaseCluster(members=[item]))

        existing_for_artist = (
            existing_releases_by_artist.get(artist_id, ())
            if existing_releases_by_artist
            else ()
        )

        for cluster in clusters:
            members = cluster.members
            # Winning date: highest precision, then DATE_SOURCE_PRECEDENCE.
            best_date_member = max(
                members,
                key=lambda m: (
                    PRECISION_RANK.get(m.raw.date_precision, 0),
                    DATE_SOURCE_PRECEDENCE.get(m.raw.source_name, 0),
                ),
            )
            winning_date = best_date_member.raw.release_date
            winning_precision = best_date_member.raw.date_precision

            # Winning display title: cleanest title by TITLE_SOURCE_PRECEDENCE.
            best_title_member = max(
                members,
                key=lambda m: TITLE_SOURCE_PRECEDENCE.get(m.raw.source_name, 0),
            )
            display_title = clean_display_title(best_title_member.raw.raw_title)
            canonical_slug = normalize_base_title(display_title)
            variants = extract_variant_tokens(canonical_slug)

            # Winning artwork: Spotify > Bandcamp > Discogs > MusicBrainz.
            artwork_candidates = [m for m in members if m.raw.artwork_url]
            artwork_url = (
                max(
                    artwork_candidates,
                    key=lambda m: ARTWORK_SOURCE_PRECEDENCE.get(m.raw.source_name, 0),
                ).raw.artwork_url
                if artwork_candidates
                else None
            )

            # Winning external_url: Spotify > Bandcamp > Discogs > MusicBrainz.
            url_candidates = [m for m in members if m.raw.external_url]
            external_url = (
                max(
                    url_candidates,
                    key=lambda m: URL_SOURCE_PRECEDENCE.get(m.raw.source_name, 0),
                ).raw.external_url
                if url_candidates
                else None
            )

            # Barcode: first non-empty raw barcode.
            barcode = next((m.raw.barcode for m in members if m.raw.barcode), None)
            norm_bc = normalize_barcode(barcode)

            # Source badges & per-source references (keep highest-precision entry per source).
            source_refs: dict[str, dict[str, str]] = {}
            for m in sorted(
                members,
                key=lambda item: PRECISION_RANK.get(item.raw.date_precision, 0),
                reverse=True,
            ):
                src = m.raw.source_name
                if src not in source_refs:
                    source_refs[src] = {
                        "id": m.raw.source_release_id,
                        "url": m.raw.external_url,
                        "raw_title": m.raw.raw_title,
                    }

            sources = _order_sources(set(source_refs.keys()))
            subtype = _pick_subtype([m.raw.release_subtype for m in members])
            artist_display = best_date_member.raw.artist_display_name

            reused_cid = _find_reusable_existing_canonical_id(
                canonical_base_title=canonical_slug,
                variants=variants,
                barcode=norm_bc,
                release_date=winning_date,
                date_precision=winning_precision,
                existing_releases=existing_for_artist,
            )
            canonical_id = reused_cid or compute_music_canonical_id(
                artist_id,
                canonical_slug,
                winning_date,
            )

            merged_results.append(
                CanonicalRelease(
                    category="MUSIC",
                    canonical_id=canonical_id,
                    release_subtype=subtype,
                    title=display_title,
                    subtitle=artist_display,
                    parent_ref=f"ARTIST#SPOTIFY#{artist_id}",
                    release_date=winning_date,
                    date_precision=winning_precision,
                    artwork_url=artwork_url,
                    external_url=external_url,
                    sources=sources,
                    source_refs=source_refs,
                    barcode=barcode,
                )
            )

    return merged_results
