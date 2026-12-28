"""Unit tests for the 3-stage multi-source music release deduplicator."""

from __future__ import annotations

import unittest

from release_radar.db.models import CanonicalRelease
from release_radar.ingestion.dedup import (
    clean_display_title,
    deduplicate_music_releases,
    normalize_barcode,
    normalize_base_title,
)
from release_radar.providers.base import RawMusicRelease


class DeduplicationUnitTests(unittest.TestCase):
    def test_stage1_normalization_strips_noise_but_preserves_remix_variants(self) -> None:
        self.assertEqual(normalize_base_title("Subsurface - Single"), "subsurface")
        self.assertEqual(normalize_base_title("Subsurface EP"), "subsurface")
        self.assertEqual(normalize_base_title("Subsurface (Deluxe Edition) [EP]"), "subsurface")
        self.assertEqual(
            normalize_base_title("Röyksopp Forever (feat. Alison Goldfrapp) - Original Mix"),
            "royksopp forever",
        )
        # Remix / VIP / Dub / Live tokens MUST be preserved as distinct slugs!
        self.assertEqual(normalize_base_title("Subsurface (Remixes) - EP"), "subsurface remixes")
        self.assertEqual(normalize_base_title("Subsurface VIP"), "subsurface vip")
        self.assertEqual(clean_display_title("Glue - Single"), "Glue")

    def test_merges_same_release_across_spotify_musicbrainz_and_discogs(self) -> None:
        artist_id = "01PnN11ovfen6xUOHfNpn3"
        raw = [
            RawMusicRelease(
                source_name="Spotify",
                source_release_id="sp_123",
                parent_spotify_artist_id=artist_id,
                artist_display_name="Overmono",
                raw_title="Subsurface - Single",
                release_subtype="SINGLE",  # Spotify groups 4-track EPs under 'single'
                release_date="2027-01-01",
                date_precision="DAY",
                external_url="https://open.spotify.com/album/sp_123",
                artwork_url="https://i.scdn.co/image/sp_art",
            ),
            RawMusicRelease(
                source_name="MusicBrainz",
                source_release_id="mb_456",
                parent_spotify_artist_id=artist_id,
                artist_display_name="Overmono",
                raw_title="Subsurface",
                release_subtype="EP",
                release_date="2026-12-20",  # Vinyl promo 12 days earlier (< 28d window)
                date_precision="DAY",
                external_url="https://musicbrainz.org/release-group/mb_456",
                artwork_url="https://coverartarchive.org/release-group/mb_456/front-500",
            ),
            RawMusicRelease(
                source_name="Discogs",
                source_release_id="dc_789",
                parent_spotify_artist_id=artist_id,
                artist_display_name="Overmono",
                raw_title="Subsurface EP",
                release_subtype="EP",
                release_date="2027",
                date_precision="YEAR",
                external_url="https://www.discogs.com/master/dc_789",
                artwork_url="https://i.discogs.com/dc_art.jpg",
            ),
        ]

        merged = deduplicate_music_releases(raw)
        self.assertEqual(len(merged), 1)
        card = merged[0]
        self.assertEqual(card.sources, ["Spotify", "MusicBrainz", "Discogs"])
        self.assertEqual(card.title, "Subsurface")
        self.assertEqual(card.release_subtype, "EP")
        self.assertEqual(card.release_date, "2027-01-01")
        self.assertEqual(card.date_precision, "DAY")
        self.assertEqual(card.artwork_url, "https://i.scdn.co/image/sp_art")
        self.assertEqual(card.external_url, "https://open.spotify.com/album/sp_123")
        self.assertEqual(set(card.source_refs.keys()), {"Spotify", "MusicBrainz", "Discogs"})

    def test_keeps_remixes_separate_from_original_ep(self) -> None:
        artist_id = "01PnN11ovfen6xUOHfNpn3"
        raw = [
            RawMusicRelease(
                source_name="Spotify",
                source_release_id="sp_orig",
                parent_spotify_artist_id=artist_id,
                artist_display_name="Overmono",
                raw_title="Subsurface - EP",
                release_subtype="EP",
                release_date="2027-01-01",
                date_precision="DAY",
                external_url="https://open.spotify.com/album/sp_orig",
            ),
            RawMusicRelease(
                source_name="Spotify",
                source_release_id="sp_rmx",
                parent_spotify_artist_id=artist_id,
                artist_display_name="Overmono",
                raw_title="Subsurface (Remixes)",
                release_subtype="EP",
                release_date="2027-01-08",
                date_precision="DAY",
                external_url="https://open.spotify.com/album/sp_rmx",
            ),
        ]
        merged = deduplicate_music_releases(raw)
        self.assertEqual(len(merged), 2)
        titles = {m.title for m in merged}
        self.assertEqual(titles, {"Subsurface", "Subsurface (Remixes)"})

    def test_merges_by_upc_ean_barcode_equivalence(self) -> None:
        self.assertEqual(normalize_barcode("012345678905"), normalize_barcode("0012345678905"))
        artist_id = "artist_bicep"
        raw = [
            RawMusicRelease(
                source_name="Spotify",
                source_release_id="sp_1",
                parent_spotify_artist_id=artist_id,
                artist_display_name="Bicep",
                raw_title="CHROMA 008 TANGZ",
                release_subtype="SINGLE",
                release_date="2027-01-15",
                date_precision="DAY",
                external_url="https://open.spotify.com/album/sp_1",
                barcode="05054429182934",
            ),
            RawMusicRelease(
                source_name="Discogs",
                source_release_id="dc_1",
                parent_spotify_artist_id=artist_id,
                artist_display_name="Bicep",
                raw_title="Tangz (Chroma 008)",
                release_subtype="SINGLE",
                release_date="2027",
                date_precision="YEAR",
                external_url="https://www.discogs.com/release/dc_1",
                barcode="5054429182934",
            ),
        ]
        merged = deduplicate_music_releases(raw)
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0].sources, ["Spotify", "Discogs"])

    def test_fuzzy_title_within_14_days_merges_but_years_apart_stays_distinct(self) -> None:
        artist_id = "artist_joy"
        raw = [
            RawMusicRelease(
                source_name="Spotify",
                source_release_id="sp_joy",
                parent_spotify_artist_id=artist_id,
                artist_display_name="Joy Orbison",
                raw_title="Do You Feel My Love",
                release_subtype="SINGLE",
                release_date="2027-01-08",
                date_precision="DAY",
                external_url="https://open.spotify.com/album/sp_joy",
            ),
            RawMusicRelease(
                source_name="MusicBrainz",
                source_release_id="mb_joy",
                parent_spotify_artist_id=artist_id,
                artist_display_name="Joy Orbison",
                raw_title="Do U Feel My Love",
                release_subtype="SINGLE",
                release_date="2027-01-06",
                date_precision="DAY",
                external_url="https://musicbrainz.org/release-group/mb_joy",
            ),
            RawMusicRelease(
                source_name="MusicBrainz",
                source_release_id="mb_old",
                parent_spotify_artist_id=artist_id,
                artist_display_name="Joy Orbison",
                raw_title="Do You Feel My Love",
                release_subtype="SINGLE",
                release_date="2019-06-01",
                date_precision="DAY",
                external_url="https://musicbrainz.org/release-group/mb_old",
            ),
        ]
        merged = deduplicate_music_releases(raw)
        self.assertEqual(len(merged), 2)
        by_year = {m.release_date[:4]: m for m in merged}
        self.assertEqual(by_year["2027"].sources, ["Spotify", "MusicBrainz"])
        self.assertEqual(by_year["2019"].sources, ["MusicBrainz"])

    def test_reuses_existing_canonical_id_across_dec_jan_boundary(self) -> None:
        artist_id = "artist_ame"
        existing = CanonicalRelease(
            category="MUSIC",
            canonical_id="M_existingdec2026a",
            release_subtype="EP",
            title="Dream House",
            subtitle="Åme",
            parent_ref=f"ARTIST#SPOTIFY#{artist_id}",
            release_date="2026",
            date_precision="YEAR",
            sources=["Discogs"],
            source_refs={"Discogs": {"id": "dc_99", "url": "https://www.discogs.com/release/99"}},
        )
        raw = [
            RawMusicRelease(
                source_name="Spotify",
                source_release_id="sp_jan",
                parent_spotify_artist_id=artist_id,
                artist_display_name="Åme",
                raw_title="Dream House - EP",
                release_subtype="EP",
                release_date="2027-01-02",
                date_precision="DAY",
                external_url="https://open.spotify.com/album/sp_jan",
            ),
            RawMusicRelease(
                source_name="Discogs",
                source_release_id="dc_99",
                parent_spotify_artist_id=artist_id,
                artist_display_name="Åme",
                raw_title="Dream House",
                release_subtype="EP",
                release_date="2026",
                date_precision="YEAR",
                external_url="https://www.discogs.com/release/99",
            ),
        ]
        merged = deduplicate_music_releases(
            raw,
            existing_releases_by_artist={artist_id: [existing]},
        )
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0].canonical_id, "M_existingdec2026a")
        self.assertEqual(merged[0].release_date, "2027-01-02")


if __name__ == "__main__":
    unittest.main()
