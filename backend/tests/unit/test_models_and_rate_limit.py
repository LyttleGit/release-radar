"""Unit tests for date bucketing, rate limiting, Retry-After backoff, and SSM secret caching."""

from __future__ import annotations

import unittest
import urllib.request
from datetime import date

from release_radar.common.http import HttpClient, HttpResponse
from release_radar.common.rate_limit import MonotonicRateLimiter, parse_retry_after
from release_radar.common.ssm import SsmSecretStore
from release_radar.db.models import (
    CanonicalRelease,
    bucket_releases_for_timeline,
    normalize_sort_date,
)

from tests.fakes import FakeSsmClient


class ModelsAndRateLimitTests(unittest.TestCase):
    def test_normalize_sort_date_precisions(self) -> None:
        self.assertEqual(normalize_sort_date("2027-01-15", "DAY"), "2027-01-15")
        self.assertEqual(normalize_sort_date("2027-02", "MONTH"), "2027-02-01")
        self.assertEqual(normalize_sort_date("2027", "YEAR"), "2027-12-31")
        self.assertEqual(normalize_sort_date("TBD", "TBD"), "9999-12-31")

    def test_timeline_bucketing_orders_and_filters_correctly(self) -> None:
        today = date(2026, 12, 28)

        def _rel(
            cid: str,
            rdate: str,
            prec: str,
            *,
            dismissed: bool = False,
        ) -> CanonicalRelease:
            return CanonicalRelease(
                category="MUSIC",
                canonical_id=cid,
                release_subtype="SINGLE",
                title=f"Title {cid}",
                subtitle="Artist",
                parent_ref="ARTIST#SPOTIFY#1",
                release_date=rdate,
                date_precision=prec,  # type: ignore[arg-type]
                sources=["Spotify"],
                source_refs={"Spotify": {"id": cid, "url": f"https://example.com/{cid}"}},
                is_dismissed=dismissed,
            )

        items = [
            _rel("out_today", "2026-12-28", "DAY"),
            _rel("friday_drop", "2027-01-01", "DAY"),
            _rel("next_month", "2027-01-15", "DAY"),
            _rel("recent_older", "2026-12-18", "DAY"),
            _rel("recent_newer", "2026-12-26", "DAY"),
            _rel("year_2027", "2027", "YEAR"),
            _rel("tbd_game", "TBD", "TBD"),
            _rel("hidden_dismissed", "2026-12-29", "DAY", dismissed=True),
        ]

        sections = bucket_releases_for_timeline(items, today, include_dismissed=False)
        self.assertEqual(
            [c["release_id"] for c in sections["this_week"]],
            ["MUSIC~out_today", "MUSIC~friday_drop"],
        )
        self.assertTrue(sections["this_week"][0]["is_out_today"])
        self.assertFalse(sections["this_week"][1]["is_out_today"])

        self.assertEqual(
            [c["release_id"] for c in sections["next_30_days"]],
            ["MUSIC~next_month"],
        )
        # Recently dropped MUST sort descending (newest drop first)!
        self.assertEqual(
            [c["release_id"] for c in sections["recently_dropped"]],
            ["MUSIC~recent_newer", "MUSIC~recent_older"],
        )
        # Later sorts ascending with 9999-12-31 TBD last.
        self.assertEqual(
            [c["release_id"] for c in sections["later"]],
            ["MUSIC~year_2027", "MUSIC~tbd_game"],
        )

        # With include_dismissed=True, dismissed card reappears in this_week.
        with_dismissed = bucket_releases_for_timeline(items, today, include_dismissed=True)
        self.assertEqual(len(with_dismissed["this_week"]), 3)

    def test_monotonic_rate_limiter_and_adaptive_slowdown(self) -> None:
        now = 100.0
        slept: list[float] = []

        def _clock() -> float:
            return now

        def _sleep(sec: float) -> None:
            nonlocal now
            slept.append(round(sec, 3))
            now += sec

        limiter = MonotonicRateLimiter(1.10, clock=_clock, sleeper=_sleep)
        self.assertEqual(limiter.acquire(), 0.0)
        now += 0.30  # Only 0.30s elapsed; must sleep 0.80s
        waited = limiter.acquire()
        self.assertAlmostEqual(waited, 0.80, places=2)

        limiter.set_adaptive_interval(2.00)
        waited_adaptive = limiter.acquire()
        self.assertAlmostEqual(waited_adaptive, 1.10, places=2)
        # Next slot was scheduled +2.00s out
        waited_after_adaptive = limiter.acquire()
        self.assertAlmostEqual(waited_after_adaptive, 2.00, places=2)

    def test_http_client_retries_429_with_retry_after(self) -> None:
        attempts = 0
        sleeps: list[float] = []

        def _transport(req: urllib.request.Request, timeout: float) -> HttpResponse:
            _ = timeout
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                return HttpResponse(
                    status_code=429,
                    headers={"Retry-After": "3"},
                    body=b'{"error":"rate_limited"}',
                    url=req.full_url,
                )
            return HttpResponse(
                status_code=200,
                headers={"Content-Type": "application/json"},
                body=b'{"ok":true}',
                url=req.full_url,
            )

        client = HttpClient(
            user_agent="ReleaseRadarTest/1.0",
            transport=_transport,
            sleeper=sleeps.append,
            jitter_fn=lambda a, b: 0.1,
        )
        resp = client.request("GET", "https://api.example.com/items")
        self.assertEqual(resp.json(), {"ok": True})
        self.assertEqual(attempts, 2)
        self.assertAlmostEqual(sleeps[0], 3.1, places=2)
        self.assertEqual(parse_retry_after("5"), 5.0)

    def test_ssm_secret_store_caches_and_treats_unconfigured_as_none(self) -> None:
        fake_ssm = FakeSsmClient(
            {
                "/release-radar/prod/tmdb/api_read_token": "tmdb_secret_123",
                "/release-radar/prod/igdb/twitch_client_id": "UNCONFIGURED",
                "/release-radar/prod/spotify/refresh_token": "old_refresh",
            }
        )
        now = 10.0
        store = SsmSecretStore(
            "/release-radar/prod",
            ssm_client=fake_ssm,
            cache_ttl_seconds=60.0,
            clock=lambda: now,
        )

        batch = store.get_secrets(
            ["tmdb/api_read_token", "igdb/twitch_client_id", "missing/key"]
        )
        self.assertEqual(batch["tmdb/api_read_token"], "tmdb_secret_123")
        self.assertIsNone(batch["igdb/twitch_client_id"])
        self.assertIsNone(batch["missing/key"])
        self.assertEqual(fake_ssm.get_calls, 1)

        # Second lookup within TTL hits cache without calling SSM again.
        self.assertEqual(store.get_secret("tmdb/api_read_token"), "tmdb_secret_123")
        self.assertEqual(fake_ssm.get_calls, 1)

        # Rotating Spotify refresh token writes SecureString and updates cache.
        store.put_spotify_refresh_token("rotated_refresh_456")
        self.assertEqual(store.get_secret("spotify/refresh_token"), "rotated_refresh_456")
        self.assertEqual(len(fake_ssm.put_calls), 1)
        self.assertEqual(
            fake_ssm.put_calls[0]["Name"],
            "/release-radar/prod/spotify/refresh_token",
        )


if __name__ == "__main__":
    unittest.main()
