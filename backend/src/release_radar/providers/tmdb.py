"""TMDB API v3 provider for in-app TV show search and episode/season air-date polling."""

from __future__ import annotations

from datetime import date
from typing import Any

from release_radar.common.http import HttpClient
from release_radar.common.rate_limit import MonotonicRateLimiter
from release_radar.db.models import CanonicalRelease, TrackedTvShow
from release_radar.providers.base import is_on_or_after_floor, parse_partial_release_date

TMDB_API_BASE = "https://api.themoviedb.org/3"
TMDB_IMAGE_W342 = "https://image.tmdb.org/t/p/w342"
TMDB_IMAGE_W500 = "https://image.tmdb.org/t/p/w500"


def _tmdb_image_url(path: Any, base: str) -> str | None:
    if isinstance(path, str) and path.startswith("/"):
        return f"{base}{path}"
    return None


class TmdbProvider:
    """Self-managed TV show search and air-date poller backed by TMDB API v3."""

    source_name = "TMDB"

    def __init__(
        self,
        *,
        api_read_token: str,
        user_agent: str,
        http_client: HttpClient | None = None,
    ) -> None:
        if not api_read_token or not api_read_token.strip():
            raise ValueError("TMDB api_read_token is required")
        self._token = api_read_token.strip()
        self._http = http_client or HttpClient(
            user_agent=user_agent,
            rate_limiter=MonotonicRateLimiter(0.10),  # 10 req/sec throttle
        )

    def _auth_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token}"}

    def search_tv_shows(self, query: str) -> list[dict[str, Any]]:
        """Search TV series on TMDB (`/3/search/tv`)."""
        cleaned = query.strip()
        if not cleaned:
            return []

        resp = self._http.request(
            "GET",
            f"{TMDB_API_BASE}/search/tv",
            params={
                "query": cleaned,
                "include_adult": "false",
                "language": "en-US",
                "page": 1,
            },
            headers=self._auth_headers(),
        )
        raw_results = (resp.json() or {}).get("results") or []
        results: list[dict[str, Any]] = []
        for item in raw_results[:20]:
            if not isinstance(item, dict) or item.get("id") is None:
                continue
            title = str(item.get("name") or item.get("original_name") or "").strip()
            if not title:
                continue
            results.append(
                {
                    "tmdb_id": int(item["id"]),
                    "title": title,
                    "first_air_date": item.get("first_air_date") or None,
                    "overview": str(item.get("overview") or ""),
                    "poster_url": _tmdb_image_url(item.get("poster_path"), TMDB_IMAGE_W342),
                }
            )
        return results

    def fetch_show_and_releases(
        self,
        tmdb_id: int,
        lookback_floor: date,
    ) -> tuple[TrackedTvShow, list[CanonicalRelease], list[str]]:
        """Fetch `/3/tv/{tmdb_id}` and extract `TrackedTvShow`, releases, and superseded SKs."""
        resp = self._http.request(
            "GET",
            f"{TMDB_API_BASE}/tv/{tmdb_id}",
            params={"language": "en-US"},
            headers=self._auth_headers(),
        )
        data = resp.json() or {}
        title = str(data.get("name") or data.get("original_name") or f"TMDB #{tmdb_id}").strip()
        poster_url = _tmdb_image_url(data.get("poster_path"), TMDB_IMAGE_W500)
        still_fallback = poster_url

        seasons_raw = [s for s in (data.get("seasons") or []) if isinstance(s, dict)]
        numbered_seasons = [
            int(s["season_number"])
            for s in seasons_raw
            if isinstance(s.get("season_number"), int) and int(s["season_number"]) > 0
        ]
        latest_season = max(numbered_seasons) if numbered_seasons else None

        show = TrackedTvShow(
            tmdb_id=int(tmdb_id),
            title=title,
            poster_url=poster_url,
            show_status=data.get("status"),
            first_air_date=data.get("first_air_date") or None,
            latest_season_number=latest_season,
        )

        show_url = f"https://www.themoviedb.org/tv/{tmdb_id}"
        parent_ref = f"TRACKED#TV#TMDB#{tmdb_id}"
        releases_by_cid: dict[str, CanonicalRelease] = {}
        seasons_with_episode_card: set[int] = set()

        def _maybe_add_episode(ep: Any) -> None:
            if not isinstance(ep, dict):
                return
            s_num = ep.get("season_number")
            e_num = ep.get("episode_number")
            if not isinstance(s_num, int) or not isinstance(e_num, int) or s_num <= 0:
                return
            rel_date, precision = parse_partial_release_date(ep.get("air_date"))
            if precision == "TBD" or not is_on_or_after_floor(
                rel_date, precision, lookback_floor
            ):
                return

            cid = f"TMDB_{tmdb_id}_S{s_num:02d}E{e_num:02d}"
            ep_name = str(ep.get("name") or "").strip()
            code_label = f"S{s_num:02d}E{e_num:02d}"
            subtitle = (
                f"{code_label} · {ep_name}"
                if ep_name and ep_name.lower() != f"episode {e_num}"
                else code_label
            )
            artwork = (
                _tmdb_image_url(ep.get("still_path"), TMDB_IMAGE_W500) or still_fallback
            )
            ep_url = f"{show_url}/season/{s_num}/episode/{e_num}"
            subtype = "SEASON_PREMIERE" if e_num == 1 else "EPISODE"

            releases_by_cid[cid] = CanonicalRelease(
                category="TV",
                canonical_id=cid,
                release_subtype=subtype,
                title=title,
                subtitle=subtitle,
                parent_ref=parent_ref,
                release_date=rel_date,
                date_precision=precision,
                artwork_url=artwork,
                external_url=ep_url,
                sources=["TMDB"],
                source_refs={
                    "TMDB": {
                        "id": str(ep.get("id") or cid),
                        "url": ep_url,
                        "raw_title": subtitle,
                    }
                },
            )
            seasons_with_episode_card.add(s_num)

        _maybe_add_episode(data.get("last_episode_to_air"))
        _maybe_add_episode(data.get("next_episode_to_air"))

        superseded_sks: list[str] = []
        for s_num in sorted(seasons_with_episode_card):
            superseded_sks.append(f"RELEASE#TV#TMDB_{tmdb_id}_S{s_num:02d}_PREMIERE")

        # Check upcoming season premiere dates where Episode 1 metadata isn't populated yet.
        for season in seasons_raw:
            season_num = season.get("season_number")
            if (
                not isinstance(season_num, int)
                or season_num <= 0
                or season_num in seasons_with_episode_card
            ):
                continue
            air_raw = season.get("air_date")
            if not air_raw:
                continue
            rel_date, precision = parse_partial_release_date(air_raw)
            if precision == "TBD" or not is_on_or_after_floor(
                rel_date, precision, lookback_floor
            ):
                continue

            cid = f"TMDB_{tmdb_id}_S{season_num:02d}_PREMIERE"
            season_name = str(season.get("name") or f"Season {season_num}").strip()
            subtitle = (
                f"{season_name} Premiere"
                if "premiere" not in season_name.lower()
                else season_name
            )
            season_poster = (
                _tmdb_image_url(season.get("poster_path"), TMDB_IMAGE_W500) or poster_url
            )
            season_url = f"{show_url}/season/{season_num}"

            releases_by_cid[cid] = CanonicalRelease(
                category="TV",
                canonical_id=cid,
                release_subtype="SEASON_PREMIERE",
                title=title,
                subtitle=subtitle,
                parent_ref=parent_ref,
                release_date=rel_date,
                date_precision=precision,
                artwork_url=season_poster,
                external_url=season_url,
                sources=["TMDB"],
                source_refs={
                    "TMDB": {
                        "id": str(season.get("id") or cid),
                        "url": season_url,
                        "raw_title": subtitle,
                    }
                },
            )

        return show, list(releases_by_cid.values()), superseded_sks
