"""IGDB v4 / Twitch OAuth2 provider for games search and release-date polling."""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any

from release_radar.common.http import HttpClient
from release_radar.common.rate_limit import MonotonicRateLimiter
from release_radar.db.models import CanonicalRelease, DatePrecision, TrackedGame
from release_radar.providers.base import is_on_or_after_floor

TWITCH_TOKEN_URL = "https://id.twitch.tv/oauth2/token"
IGDB_GAMES_URL = "https://api.igdb.com/v4/games"
IGDB_COVER_BASE = "https://images.igdb.com/igdb/image/upload/t_cover_big"


def _cover_url_from_raw(cover_obj: Any) -> str | None:
    if isinstance(cover_obj, dict) and cover_obj.get("image_id"):
        return f"{IGDB_COVER_BASE}/{cover_obj['image_id']}.jpg"
    return None


def _platforms_from_raw(platforms_obj: Any) -> list[str]:
    if not isinstance(platforms_obj, list):
        return []
    labels: list[str] = []
    for p in platforms_obj:
        if isinstance(p, dict):
            label = str(p.get("abbreviation") or p.get("name") or "").strip()
            if label and label not in labels:
                labels.append(label)
    return labels


def _extract_igdb_release_date(raw_game: dict[str, Any]) -> tuple[str, DatePrecision]:
    first_ts = raw_game.get("first_release_date")
    if isinstance(first_ts, (int, float)) and first_ts > 0:
        dt = datetime.fromtimestamp(first_ts, tz=UTC).date()
        return (dt.isoformat(), "DAY")

    # Inspect structured release_dates entries for year/month granularity when exact day is absent.
    years: list[int] = []
    year_months: list[tuple[int, int]] = []
    for rd in raw_game.get("release_dates") or []:
        if not isinstance(rd, dict):
            continue
        ts = rd.get("date")
        if isinstance(ts, (int, float)) and ts > 0:
            dt = datetime.fromtimestamp(ts, tz=UTC).date()
            return (dt.isoformat(), "DAY")
        y = rd.get("y")
        m = rd.get("m")
        if isinstance(y, int) and 1970 <= y <= 2100:
            if isinstance(m, int) and 1 <= m <= 12:
                year_months.append((y, m))
            else:
                years.append(y)

    if year_months:
        y, m = min(year_months)
        return (f"{y:04d}-{m:02d}", "MONTH")
    if years:
        return (f"{min(years):04d}", "YEAR")
    return ("TBD", "TBD")


class IgdbProvider:
    """Placeholder-ready IGDB v4 client authenticated via Twitch Client Credentials."""

    source_name = "IGDB"

    def __init__(
        self,
        *,
        twitch_client_id: str,
        twitch_client_secret: str,
        user_agent: str,
        http_client: HttpClient | None = None,
        token_cache_getter: Callable[[], str | None] | None = None,
        token_cache_setter: Callable[[str, int], None] | None = None,
        clock_epoch: Callable[[], int] = lambda: int(time.time()),
    ) -> None:
        if not twitch_client_id or not twitch_client_secret:
            raise ValueError("IGDB requires twitch_client_id and twitch_client_secret")
        self._client_id = twitch_client_id.strip()
        self._client_secret = twitch_client_secret.strip()
        self._token_getter = token_cache_getter
        self._token_setter = token_cache_setter
        self._clock_epoch = clock_epoch
        self._http = http_client or HttpClient(
            user_agent=user_agent,
            rate_limiter=MonotonicRateLimiter(0.26),  # <= 4 req/sec IGDB limit
        )
        self._access_token: str | None = None

    def authenticate(self) -> str:
        if self._access_token:
            return self._access_token

        if self._token_getter is not None:
            cached = self._token_getter()
            if cached:
                self._access_token = cached
                return cached

        resp = self._http.request(
            "POST",
            TWITCH_TOKEN_URL,
            form_body={
                "client_id": self._client_id,
                "client_secret": self._client_secret,
                "grant_type": "client_credentials",
            },
        )
        payload = resp.json() or {}
        token = payload.get("access_token")
        if not token:
            raise RuntimeError("Twitch OAuth2 token response missing access_token")

        expires_in = int(payload.get("expires_in") or 3600)
        expires_at = self._clock_epoch() + expires_in
        self._access_token = str(token)

        if self._token_setter is not None:
            self._token_setter(self._access_token, expires_at)
        return self._access_token

    def _igdb_headers(self) -> dict[str, str]:
        token = self.authenticate()
        return {
            "Client-ID": self._client_id,
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "Content-Type": "text/plain",
        }

    def search_games(self, query: str) -> list[dict[str, Any]]:
        cleaned = query.strip().replace('"', '\\"').replace(";", " ")
        if not cleaned:
            return []

        apicalypse = (
            f'search "{cleaned}"; '
            "fields name,first_release_date,cover.image_id,"
            "platforms.abbreviation,platforms.name,release_dates.y,release_dates.m; "
            "limit 15;"
        )
        resp = self._http.request(
            "POST",
            IGDB_GAMES_URL,
            headers=self._igdb_headers(),
            raw_body=apicalypse,
        )
        items = resp.json() or []
        results: list[dict[str, Any]] = []
        for raw in items:
            if not isinstance(raw, dict) or raw.get("id") is None:
                continue
            title = str(raw.get("name") or "").strip()
            if not title:
                continue
            rel_date, _ = _extract_igdb_release_date(raw)
            results.append(
                {
                    "igdb_id": int(raw["id"]),
                    "title": title,
                    "cover_url": _cover_url_from_raw(raw.get("cover")),
                    "platforms": _platforms_from_raw(raw.get("platforms")),
                    "first_release_date": None if rel_date == "TBD" else rel_date,
                }
            )
        return results

    def fetch_games_and_releases(
        self,
        igdb_ids: list[int],
        lookback_floor: date,
    ) -> tuple[list[TrackedGame], list[CanonicalRelease]]:
        """Batch-fetch up to 50 tracked games per Apicalypse query."""
        clean_ids = sorted({int(gid) for gid in igdb_ids if int(gid) > 0})
        if not clean_ids:
            return [], []

        tracked_games: list[TrackedGame] = []
        releases: list[CanonicalRelease] = []

        for idx in range(0, len(clean_ids), 50):
            chunk = clean_ids[idx : idx + 50]
            id_csv = ",".join(str(i) for i in chunk)
            apicalypse = (
                "fields name,url,first_release_date,cover.image_id,"
                "platforms.abbreviation,platforms.name,release_dates.date,release_dates.y,release_dates.m; "
                f"where id = ({id_csv}); "
                f"limit {len(chunk)};"
            )
            resp = self._http.request(
                "POST",
                IGDB_GAMES_URL,
                headers=self._igdb_headers(),
                raw_body=apicalypse,
            )
            for raw in resp.json() or []:
                if not isinstance(raw, dict) or raw.get("id") is None:
                    continue
                gid = int(raw["id"])
                title = str(raw.get("name") or f"IGDB #{gid}").strip()
                cover_url = _cover_url_from_raw(raw.get("cover"))
                platforms = _platforms_from_raw(raw.get("platforms"))
                rel_date, precision = _extract_igdb_release_date(raw)
                status = "TBD" if precision == "TBD" else "ANNOUNCED"

                game = TrackedGame(
                    igdb_id=gid,
                    title=title,
                    cover_url=cover_url,
                    platforms=platforms,
                    release_status=status,
                    release_date=None if rel_date == "TBD" else rel_date,
                )
                tracked_games.append(game)

                if not is_on_or_after_floor(rel_date, precision, lookback_floor):
                    continue

                ext_url = str(raw.get("url") or f"https://www.igdb.com/games/{gid}")
                subtitle = ", ".join(platforms[:4]) if platforms else "Game Release"
                cid = f"IGDB_{gid}"
                releases.append(
                    CanonicalRelease(
                        category="GAMES",
                        canonical_id=cid,
                        release_subtype="GAME",
                        title=title,
                        subtitle=subtitle,
                        parent_ref=f"TRACKED#GAMES#IGDB#{gid}",
                        release_date=rel_date,
                        date_precision=precision,
                        artwork_url=cover_url,
                        external_url=ext_url,
                        sources=["IGDB"],
                        source_refs={
                            "IGDB": {
                                "id": str(gid),
                                "url": ext_url,
                                "raw_title": title,
                            }
                        },
                    )
                )

        return tracked_games, releases
