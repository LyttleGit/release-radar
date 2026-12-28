"""End-to-end integration tests for IngestionOrchestrator and all 13 HTTP API routes."""

from __future__ import annotations

import json
import unittest
from datetime import UTC, date, datetime
from typing import Any

from release_radar.api.handler import ApiApp
from release_radar.common.config import AppConfig
from release_radar.common.http import HttpClient
from release_radar.common.rate_limit import MonotonicRateLimiter
from release_radar.common.ssm import SsmSecretStore
from release_radar.db.repository import ReleaseRadarRepository
from release_radar.ingestion.orchestrator import IngestionOrchestrator
from release_radar.providers.discogs import DiscogsProvider
from release_radar.providers.musicbrainz import MusicBrainzProvider
from release_radar.providers.spotify import SpotifyProvider
from release_radar.providers.tmdb import TmdbProvider

from tests.fakes import (
    FakeDynamoDbClient,
    FakeHttpTransport,
    FakeLambdaClient,
    FakeSsmClient,
)

OWNER_SUB = "c4a8f120-9b11-4e2c-8d10-112233445566"
TEST_UA = "ReleaseRadar/0.1.0 ( https://github.com/LyttleGit/release-radar )"


def _api_event(
    route_key: str,
    *,
    sub: str | None = OWNER_SUB,
    path_params: dict[str, str] | None = None,
    query_params: dict[str, str] | None = None,
    body: dict[str, Any] | None = None,
) -> dict[str, Any]:
    authorizer: dict[str, Any] = {}
    if sub is not None:
        authorizer = {"jwt": {"claims": {"sub": sub}}}
    return {
        "version": "2.0",
        "routeKey": route_key,
        "pathParameters": path_params or {},
        "queryStringParameters": query_params or {},
        "body": json.dumps(body) if body is not None else None,
        "requestContext": {
            "requestId": "req-test-001",
            "authorizer": authorizer,
        },
    }


class EndToEndApiAndIngestionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ddb = FakeDynamoDbClient()
        self.ssm_client = FakeSsmClient(
            {
                "/release-radar/prod/tmdb/api_read_token": "tmdb_token_abc",
                "/release-radar/prod/igdb/twitch_client_id": "UNCONFIGURED",
                "/release-radar/prod/igdb/twitch_client_secret": "UNCONFIGURED",
            }
        )
        self.lambda_client = FakeLambdaClient()
        self.transport = FakeHttpTransport()
        self.http_client = HttpClient(
            user_agent=TEST_UA,
            rate_limiter=MonotonicRateLimiter(0.0, sleeper=lambda _: None),
            transport=self.transport,
            sleeper=lambda _: None,
        )
        self.config = AppConfig(
            table_name="release-radar-prod",
            ssm_prefix="/release-radar/prod",
            owner_user_id=OWNER_SUB,
            ingestion_function_name="release-radar-prod-ingestion",
            http_user_agent=TEST_UA,
            environment="prod",
            log_level="INFO",
            aws_region="eu-west-2",
        )
        self.repo = ReleaseRadarRepository("release-radar-prod", ddb_client=self.ddb)
        self.ssm = SsmSecretStore("/release-radar/prod", ssm_client=self.ssm_client)
        self.app = ApiApp(
            config=self.config,
            repository=self.repo,
            ssm_store=self.ssm,
            lambda_client=self.lambda_client,
            http_client=self.http_client,
        )

        # Wire external mock HTTP endpoints
        self.transport.add_json_route(
            "accounts.spotify.com/api/token",
            {"access_token": "sp_tok"},
            method="POST",
        )
        self.transport.add_json_route(
            "/v1/me/following",
            {
                "artists": {
                    "items": [
                        {
                            "id": "01PnN11ovfen6xUOHfNpn3",
                            "name": "Overmono",
                            "genres": ["uk electronic"],
                            "images": [{"url": "https://i.scdn.co/image/overmono"}],
                        }
                    ],
                    "cursors": {"after": None},
                    "next": None,
                }
            },
        )
        self.transport.add_json_route("time_range=short_term", {"items": []})
        self.transport.add_json_route("time_range=medium_term", {"items": []})
        self.transport.add_json_route(
            "/v1/artists/01PnN11ovfen6xUOHfNpn3/albums",
            {
                "items": [
                    {
                        "id": "sp_subsurface",
                        "name": "Subsurface - Single",
                        "album_type": "single",
                        "album_group": "single",
                        "total_tracks": 4,
                        "release_date": "2026-12-30",
                        "artists": [{"id": "01PnN11ovfen6xUOHfNpn3", "name": "Overmono"}],
                        "images": [{"url": "https://i.scdn.co/image/subsurface"}],
                        "external_urls": {
                            "spotify": "https://open.spotify.com/album/sp_subsurface"
                        },
                    }
                ]
            },
        )
        self.transport.add_json_route(
            "/ws/2/artist/?",
            {
                "artists": [
                    {
                        "id": "mbid-overmono",
                        "name": "Overmono",
                        "tags": [{"name": "electronic"}],
                    }
                ]
            },
        )
        self.transport.add_json_route(
            "/ws/2/artist/mbid-overmono",
            {
                "release-groups": [
                    {
                        "id": "rg-subsurface",
                        "title": "Subsurface",
                        "primary-type": "EP",
                        "secondary-types": [],
                        "first-release-date": "2026-12-30",
                    }
                ]
            },
        )
        self.transport.add_json_route(
            "/database/search",
            {"results": [{"id": 777111, "title": "Overmono"}]},
        )
        self.transport.add_json_route(
            "/artists/777111/releases",
            {
                "releases": [
                    {
                        "id": 3194821,
                        "title": "Subsurface EP",
                        "year": 2026,
                        "role": "Main",
                        "type": "master",
                        "format": "12\", EP",
                    }
                ]
            },
        )
        self.transport.add_json_route(
            "/3/search/tv",
            {
                "results": [
                    {
                        "id": 95396,
                        "name": "Severance",
                        "first_air_date": "2022-02-17",
                        "overview": "Office workers.",
                        "poster_path": "/sev.jpg",
                    }
                ]
            },
        )
        self.transport.add_json_route(
            "/3/tv/95396",
            {
                "id": 95396,
                "name": "Severance",
                "status": "Returning Series",
                "first_air_date": "2022-02-17",
                "poster_path": "/sev.jpg",
                "next_episode_to_air": {
                    "id": 1001,
                    "season_number": 2,
                    "episode_number": 1,
                    "name": "Hello, Ms. Cobel",
                    "air_date": "2027-01-17",
                },
                "seasons": [{"season_number": 2, "air_date": "2027-01-17", "name": "Season 2"}],
            },
        )

    def test_auth_enforces_cognito_jwt_and_single_owner_sub(self) -> None:
        unauth = self.app.handle(_api_event("GET /v1/releases", sub=None))
        self.assertEqual(unauth["statusCode"], 401)

        wrong_user = self.app.handle(_api_event("GET /v1/releases", sub="intruder-sub-999"))
        self.assertEqual(wrong_user["statusCode"], 403)

    def test_full_ingestion_deduplication_state_preservation_and_api_routes(self) -> None:
        fixed_now = datetime(2026, 12, 28, 12, 0, 0, tzinfo=UTC)
        fixed_today = date(2026, 12, 28)

        sp = SpotifyProvider(
            client_id="cid",
            client_secret="csec",
            refresh_token="rtok",
            user_agent=TEST_UA,
            http_client=self.http_client,
        )
        mb = MusicBrainzProvider(user_agent=TEST_UA, http_client=self.http_client)
        dc = DiscogsProvider(
            personal_access_token="pat",
            user_agent=TEST_UA,
            http_client=self.http_client,
        )
        tmdb = TmdbProvider(
            api_read_token="tmdb_token_abc",
            user_agent=TEST_UA,
            http_client=self.http_client,
        )

        orchestrator = IngestionOrchestrator(
            repository=self.repo,
            user_id=OWNER_SUB,
            spotify_provider=sp,
            music_providers=[sp, mb, dc],
            tmdb_provider=tmdb,
            today_fn=lambda: fixed_today,
            now_utc_fn=lambda: fixed_now,
        )

        # 1. First scheduled ingestion run
        res1 = orchestrator.run(trigger="SCHEDULED")
        self.assertEqual(res1["status"], "COMPLETED")
        self.assertEqual(res1["stats"]["artists_scanned_this_run"], 1)
        self.assertEqual(res1["stats"]["music_releases_upserted"], 1)

        # Verify GET /v1/artists shows cached MusicBrainz & Discogs IDs
        artists_resp = self.app.handle(_api_event("GET /v1/artists"))
        self.assertEqual(artists_resp["statusCode"], 200)
        artists_body = json.loads(artists_resp["body"])
        self.assertEqual(artists_body["count"], 1)
        self.assertEqual(artists_body["items"][0]["mbid"], "mbid-overmono")
        self.assertEqual(artists_body["items"][0]["discogs_artist_id"], "777111")

        # 2. Track a TV show via POST /v1/tracked/tv & search annotation via GET /v1/search/tv
        track_tv_resp = self.app.handle(
            _api_event("POST /v1/tracked/tv", body={"tmdb_id": 95396})
        )
        self.assertEqual(track_tv_resp["statusCode"], 201)
        self.assertEqual(json.loads(track_tv_resp["body"])["releases_hydrated"], 1)

        search_tv_resp = self.app.handle(
            _api_event("GET /v1/search/tv", query_params={"q": "severance"})
        )
        self.assertEqual(search_tv_resp["statusCode"], 200)
        self.assertTrue(json.loads(search_tv_resp["body"])["results"][0]["is_tracked"])

        # 3. Placeholder-ready Games endpoints (IGDB unconfigured in SSM)
        search_games_resp = self.app.handle(
            _api_event("GET /v1/search/games", query_params={"q": "silksong"})
        )
        self.assertEqual(search_games_resp["statusCode"], 200)
        self.assertEqual(
            json.loads(search_games_resp["body"]),
            {"provider_configured": False, "results": []},
        )

        track_game_resp = self.app.handle(
            _api_event(
                "POST /v1/tracked/games",
                body={
                    "custom_title": "Hollow Knight: Silksong",
                    "release_date": "TBD",
                    "platforms": ["PC", "Switch"],
                },
            )
        )
        self.assertEqual(track_game_resp["statusCode"], 201)
        tracked_game_id = json.loads(track_game_resp["body"])["tracked"]["igdb_id"]

        # 4. Query unified feed (GET /v1/releases) and category-filtered feeds
        feed_resp = self.app.handle(_api_event("GET /v1/releases"))
        self.assertEqual(feed_resp["statusCode"], 200)
        feed_body = json.loads(feed_resp["body"])
        self.assertEqual(feed_body["counts"]["total"], 3)
        self.assertEqual(feed_body["counts"]["this_week"], 1)  # Overmono 2026-12-30
        self.assertEqual(feed_body["counts"]["next_30_days"], 1)  # Severance 2027-01-17
        self.assertEqual(feed_body["counts"]["later"], 1)  # Silksong TBD

        music_card = feed_body["sections"]["this_week"][0]
        self.assertEqual(music_card["sources"], ["Spotify", "MusicBrainz", "Discogs"])
        self.assertEqual(music_card["release_subtype"], "EP")
        music_release_id = music_card["release_id"]

        # Filter chip: category=TV uses GSI2
        tv_only_resp = self.app.handle(
            _api_event("GET /v1/releases", query_params={"category": "TV"})
        )
        self.assertEqual(json.loads(tv_only_resp["body"])["counts"]["total"], 1)

        # 5. Mark music release as seen via PATCH /v1/releases/{release_id}
        patch_resp = self.app.handle(
            _api_event(
                "PATCH /v1/releases/{release_id}",
                path_params={"release_id": music_release_id},
                body={"is_seen": True},
            )
        )
        self.assertEqual(patch_resp["statusCode"], 200)
        self.assertTrue(json.loads(patch_resp["body"])["is_seen"])

        # 6. Re-run ingestion -> verify cached MBID/Discogs skip search queries AND is_seen stays True!
        req_count_before = len(self.transport.requests)
        orchestrator.run(trigger="SCHEDULED")
        new_urls = [r.full_url for r in self.transport.requests[req_count_before:]]
        self.assertFalse(any("/ws/2/artist/?" in u for u in new_urls))
        self.assertFalse(any("/database/search" in u for u in new_urls))

        feed_after = json.loads(
            self.app.handle(_api_event("GET /v1/releases"))["body"]
        )
        self.assertTrue(feed_after["sections"]["this_week"][0]["is_seen"])

        # 7. Untrack TV show & Game -> cascade deletes their timeline cards
        del_tv = self.app.handle(
            _api_event(
                "DELETE /v1/tracked/tv/{tmdb_id}",
                path_params={"tmdb_id": "95396"},
            )
        )
        self.assertEqual(del_tv["statusCode"], 200)
        self.assertEqual(json.loads(del_tv["body"])["releases_purged"], 1)

        del_game = self.app.handle(
            _api_event(
                "DELETE /v1/tracked/games/{igdb_id}",
                path_params={"igdb_id": str(tracked_game_id)},
            )
        )
        self.assertEqual(del_game["statusCode"], 200)
        self.assertEqual(json.loads(del_game["body"])["releases_purged"], 1)

        # 8. Manual Force Refresh (`POST /v1/sync`) lock & adoption
        sync_resp = self.app.handle(_api_event("POST /v1/sync"))
        self.assertEqual(sync_resp["statusCode"], 202)
        manual_run_id = json.loads(sync_resp["body"])["run_id"]
        self.assertEqual(len(self.lambda_client.invocations), 1)

        # Immediate second tap returns 409 Conflict (SYNC_ALREADY_RUNNING)
        conflict_resp = self.app.handle(_api_event("POST /v1/sync"))
        self.assertEqual(conflict_resp["statusCode"], 409)
        self.assertEqual(
            json.loads(conflict_resp["body"])["error"]["code"],
            "SYNC_ALREADY_RUNNING",
        )

        # Ingestion Lambda adopts the pre-acquired manual_run_id and completes cleanly
        adopted_res = orchestrator.run(trigger="MANUAL", run_id=manual_run_id)
        self.assertEqual(adopted_res["status"], "COMPLETED")

        status_resp = self.app.handle(_api_event("GET /v1/sync/status"))
        self.assertEqual(status_resp["statusCode"], 200)
        self.assertEqual(json.loads(status_resp["body"])["status"], "COMPLETED")


if __name__ == "__main__":
    unittest.main()
