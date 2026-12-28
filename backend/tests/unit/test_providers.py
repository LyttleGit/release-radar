"""Unit tests for Spotify, MusicBrainz, Discogs, Bandcamp RSS, TMDB, and IGDB providers."""

from __future__ import annotations

import unittest
from datetime import date

from release_radar.common.http import HttpClient
from release_radar.common.rate_limit import MonotonicRateLimiter
from release_radar.providers.bandcamp_rss import BandcampRssProvider, parse_bandcamp_rss_xml
from release_radar.providers.base import ArtistContext, MusicReleaseProvider
from release_radar.providers.discogs import DiscogsProvider
from release_radar.providers.igdb import IgdbProvider
from release_radar.providers.musicbrainz import MusicBrainzProvider
from release_radar.providers.spotify import SpotifyProvider
from release_radar.providers.tmdb import TmdbProvider

from tests.fakes import FakeHttpTransport

TEST_UA = "ReleaseRadar/0.1.0 ( https://github.com/LyttleGit/release-radar )"


def _fast_http(transport: FakeHttpTransport, interval: float = 0.0) -> HttpClient:
    return HttpClient(
        user_agent=TEST_UA,
        rate_limiter=MonotonicRateLimiter(interval, sleeper=lambda _: None),
        transport=transport,
        sleeper=lambda _: None,
    )


class ProvidersUnitTests(unittest.TestCase):
    def test_spotify_discovery_token_rotation_and_album_filtering(self) -> None:
        transport = FakeHttpTransport()
        rotated_tokens: list[str] = []

        transport.add_json_route(
            "accounts.spotify.com/api/token",
            {"access_token": "sp_access_1", "refresh_token": "sp_refresh_rotated"},
            method="POST",
        )
        transport.add_json_route(
            "/v1/me/following",
            {
                "artists": {
                    "items": [
                        {
                            "id": "art_bicep",
                            "name": "Bicep",
                            "genres": ["uk electronic", "breakbeat"],
                            "images": [{"url": "https://i.scdn.co/image/bicep"}],
                        }
                    ],
                    "cursors": {"after": None},
                    "next": None,
                }
            },
        )
        transport.add_json_route(
            "time_range=short_term",
            {
                "items": [
                    {
                        "id": "art_bicep",
                        "name": "Bicep",
                        "genres": ["uk electronic"],
                        "images": [],
                    },
                    {
                        "id": "art_overmono",
                        "name": "Overmono",
                        "genres": ["uk garage"],
                        "images": [{"url": "https://i.scdn.co/image/overmono"}],
                    },
                ]
            },
        )
        transport.add_json_route("time_range=medium_term", {"items": []})
        transport.add_json_route(
            "/v1/artists/art_bicep/albums",
            {
                "items": [
                    {
                        "id": "alb_new_ep",
                        "name": "CHROMA 009",
                        "album_type": "single",
                        "album_group": "single",
                        "total_tracks": 4,
                        "release_date": "2027-01-01",
                        "artists": [{"id": "art_bicep", "name": "Bicep"}],
                        "images": [{"url": "https://i.scdn.co/image/chroma9"}],
                        "external_urls": {"spotify": "https://open.spotify.com/album/alb_new_ep"},
                    },
                    {
                        "id": "alb_old",
                        "name": "Isles",
                        "album_type": "album",
                        "album_group": "album",
                        "total_tracks": 10,
                        "release_date": "2021-01-22",
                        "artists": [{"id": "art_bicep", "name": "Bicep"}],
                        "images": [],
                    },
                    {
                        "id": "alb_comp",
                        "name": "Various Club Hits",
                        "album_type": "compilation",
                        "album_group": "appears_on",
                        "total_tracks": 20,
                        "release_date": "2027-01-02",
                        "artists": [{"id": "various", "name": "Various Artists"}],
                    },
                ]
            },
        )

        provider = SpotifyProvider(
            client_id="cid",
            client_secret="csec",
            refresh_token="sp_refresh_initial",
            user_agent=TEST_UA,
            http_client=_fast_http(transport),
            on_refresh_token_rotated=rotated_tokens.append,
        )
        self.assertIsInstance(provider, MusicReleaseProvider)

        artists = provider.discover_favourite_artists()
        self.assertEqual(rotated_tokens, ["sp_refresh_rotated"])
        self.assertEqual(len(artists), 2)
        bicep = next(a for a in artists if a.spotify_id == "art_bicep")
        self.assertEqual(bicep.discovery_sources, ["following", "top_short_term"])

        ctx = ArtistContext(
            spotify_id="art_bicep",
            name="Bicep",
            normalized_name="bicep",
            genres=bicep.genres,
        )
        rels = provider.fetch_recent_and_upcoming(ctx, "art_bicep", date(2026, 12, 14))
        self.assertEqual(len(rels), 1)
        self.assertEqual(rels[0].raw_title, "CHROMA 009")
        self.assertEqual(rels[0].release_subtype, "EP")  # 4-track Spotify single -> EP
        self.assertIn("Isles", provider.get_known_titles("art_bicep"))

    def test_musicbrainz_homonym_disambiguation_and_user_agent(self) -> None:
        transport = FakeHttpTransport()
        transport.add_json_route(
            "/ws/2/artist/?",
            {
                "artists": [
                    {
                        "id": "mbid-rock-band",
                        "name": "Bicep",
                        "disambiguation": "90s punk band",
                        "tags": [{"name": "punk"}],
                    },
                    {
                        "id": "mbid-electronic-duo",
                        "name": "Bicep",
                        "disambiguation": "Belfast electronic music duo",
                        "tags": [{"name": "electronic"}, {"name": "house"}],
                    },
                ]
            },
        )
        transport.add_json_route(
            "/ws/2/artist/mbid-rock-band",
            {"release-groups": [{"id": "rg_punk", "title": "Garage Days", "primary-type": "Album"}]},
        )
        transport.add_json_route(
            "/ws/2/artist/mbid-electronic-duo",
            {
                "release-groups": [
                    {
                        "id": "rg_isles",
                        "title": "Isles",
                        "primary-type": "Album",
                        "secondary-types": [],
                        "first-release-date": "2021-01-22",
                    },
                    {
                        "id": "rg_chroma",
                        "title": "CHROMA 009",
                        "primary-type": "Single",
                        "secondary-types": ["EP"],
                        "first-release-date": "2027-01-01",
                    },
                    {
                        "id": "rg_comp",
                        "title": "Best Of Compilation",
                        "primary-type": "Album",
                        "secondary-types": ["Compilation"],
                        "first-release-date": "2027-01-05",
                    },
                ]
            },
        )

        mb = MusicBrainzProvider(user_agent=TEST_UA, http_client=_fast_http(transport, 1.10))
        ctx = ArtistContext(
            spotify_id="art_bicep",
            name="Bicep",
            normalized_name="bicep",
            genres=["electronic"],
            known_album_titles=("Isles",),
        )
        resolved = mb.resolve_artist_id(ctx)
        self.assertEqual(resolved, "mbid-electronic-duo")
        self.assertEqual(transport.requests[0].get_header("User-agent"), TEST_UA)

        rels = mb.fetch_recent_and_upcoming(ctx, resolved, date(2026, 12, 14))
        self.assertEqual(len(rels), 1)
        self.assertEqual(rels[0].raw_title, "CHROMA 009")
        self.assertEqual(rels[0].release_subtype, "EP")

    def test_discogs_suffix_stripping_adaptive_ratelimit_and_main_role_filter(self) -> None:
        transport = FakeHttpTransport()
        transport.add_json_route(
            "/database/search",
            {
                "results": [
                    {"id": 111, "title": "Bicep"},
                    {"id": 222, "title": "Bicep (2)"},
                ]
            },
            headers={"X-Discogs-Ratelimit-Remaining": "5"},
        )
        transport.add_json_route(
            "/artists/111/releases",
            {"releases": [{"id": 9001, "title": "Unrelated Rock Tape", "year": 1995, "role": "Main"}]},
            headers={"X-Discogs-Ratelimit-Remaining": "4"},
        )
        transport.add_json_route(
            "/artists/222/releases",
            {
                "releases": [
                    {"id": 9002, "title": "Isles", "year": 2021, "role": "Main", "type": "master"},
                    {
                        "id": 9003,
                        "title": "CHROMA 009 EP",
                        "year": 2027,
                        "role": "Main",
                        "type": "master",
                        "format": "12\", EP",
                        "thumb": "https://i.discogs.com/chroma9.jpg",
                    },
                    {
                        "id": 9004,
                        "title": "Fabriclive Mix",
                        "year": 2027,
                        "role": "TrackAppearance",
                        "type": "release",
                    },
                ]
            },
            headers={"X-Discogs-Ratelimit-Remaining": "4"},
        )

        http_client = _fast_http(transport, 1.05)
        discogs = DiscogsProvider(
            personal_access_token="pat_secret",
            user_agent=TEST_UA,
            http_client=http_client,
        )
        ctx = ArtistContext(
            spotify_id="art_bicep",
            name="Bicep",
            normalized_name="bicep",
            known_album_titles=("Isles",),
        )
        resolved = discogs.resolve_artist_id(ctx)
        self.assertEqual(resolved, "222")
        # Low X-Discogs-Ratelimit-Remaining (<8) slowed limiter from 1.05s to 2.00s!
        assert http_client.rate_limiter is not None
        self.assertAlmostEqual(http_client.rate_limiter.current_interval, 2.00)
        self.assertEqual(
            transport.requests[0].get_header("Authorization"),
            "Discogs token=pat_secret",
        )

        rels = discogs.fetch_recent_and_upcoming(ctx, "222", date(2026, 12, 14))
        self.assertEqual(len(rels), 1)
        self.assertEqual(rels[0].raw_title, "CHROMA 009 EP")
        self.assertEqual(rels[0].release_subtype, "EP")

    def test_bandcamp_rss_provider_protocol_and_xml_parser(self) -> None:
        transport = FakeHttpTransport()
        bc = BandcampRssProvider(user_agent=TEST_UA, http_client=_fast_http(transport))
        self.assertIsInstance(bc, MusicReleaseProvider)

        ctx = ArtistContext(spotify_id="sp_1", name="Overmono", normalized_name="overmono")
        self.assertIsNone(bc.resolve_artist_id(ctx))

        sample_rss = """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"><channel>
          <item>
            <title>Overmono - Good Lies EP</title>
            <link>https://overmono.bandcamp.com/album/good-lies-ep</link>
            <guid>bc-guid-1</guid>
            <pubDate>Fri, 01 Jan 2027 00:00:00 GMT</pubDate>
          </item>
        </channel></rss>"""
        parsed = parse_bandcamp_rss_xml(
            sample_rss,
            artist=ctx,
            lookback_floor=date(2026, 12, 14),
        )
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0].source_name, "Bandcamp")
        self.assertEqual(parsed[0].raw_title, "Good Lies EP")
        self.assertEqual(parsed[0].release_date, "2027-01-01")

    def test_tmdb_and_igdb_providers(self) -> None:
        transport = FakeHttpTransport()
        transport.add_json_route(
            "/3/search/tv",
            {
                "results": [
                    {
                        "id": 95396,
                        "name": "Severance",
                        "first_air_date": "2022-02-17",
                        "overview": "Lumon Industries.",
                        "poster_path": "/sev.jpg",
                    }
                ]
            },
        )
        transport.add_json_route(
            "/3/tv/95396",
            {
                "id": 95396,
                "name": "Severance",
                "status": "Returning Series",
                "first_air_date": "2022-02-17",
                "poster_path": "/sev.jpg",
                "last_episode_to_air": {
                    "id": 501,
                    "season_number": 2,
                    "episode_number": 9,
                    "name": "The After Hours",
                    "air_date": "2026-12-25",
                },
                "next_episode_to_air": {
                    "id": 502,
                    "season_number": 2,
                    "episode_number": 10,
                    "name": "Cold Harbor",
                    "air_date": "2027-01-01",
                },
                "seasons": [
                    {"season_number": 2, "air_date": "2026-10-20", "name": "Season 2"},
                    {"season_number": 3, "air_date": "2027-09-15", "name": "Season 3"},
                ],
            },
        )
        transport.add_json_route(
            "id.twitch.tv/oauth2/token",
            {"access_token": "twitch_tok_123", "expires_in": 5000000},
            method="POST",
        )
        transport.add_json_route(
            "api.igdb.com/v4/games",
            [
                {
                    "id": 26192,
                    "name": "Hollow Knight: Silksong",
                    "cover": {"image_id": "co5abc"},
                    "platforms": [{"abbreviation": "PC"}, {"abbreviation": "Switch"}],
                    "release_dates": [{"y": 2027}],
                }
            ],
            method="POST",
        )

        tmdb = TmdbProvider(
            api_read_token="tmdb_tok",
            user_agent=TEST_UA,
            http_client=_fast_http(transport),
        )
        hits = tmdb.search_tv_shows("severance")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["tmdb_id"], 95396)

        show, tv_rels, superseded = tmdb.fetch_show_and_releases(95396, date(2026, 12, 14))
        self.assertEqual(show.title, "Severance")
        self.assertEqual(len(tv_rels), 3)  # S02E09, S02E10, and S03_PREMIERE
        self.assertIn("RELEASE#TV#TMDB_95396_S02_PREMIERE", superseded)

        cached_tokens: dict[str, tuple[str, int]] = {}
        igdb = IgdbProvider(
            twitch_client_id="tw_id",
            twitch_client_secret="tw_sec",
            user_agent=TEST_UA,
            http_client=_fast_http(transport),
            token_cache_getter=lambda: (
                cached_tokens["igdb"][0] if "igdb" in cached_tokens else None
            ),
            token_cache_setter=lambda t, e: cached_tokens.__setitem__("igdb", (t, e)),
        )
        games, game_rels = igdb.fetch_games_and_releases([26192], date(2026, 12, 14))
        self.assertEqual(len(games), 1)
        self.assertEqual(len(game_rels), 1)
        self.assertEqual(game_rels[0].release_date, "2027")
        self.assertEqual(cached_tokens["igdb"][0], "twitch_tok_123")


if __name__ == "__main__":
    unittest.main()
