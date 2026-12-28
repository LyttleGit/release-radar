"""End-to-end ingestion orchestrator coordinating Spotify, MusicBrainz, Discogs, TMDB, and IGDB."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, date, datetime, timedelta
from typing import Any

from release_radar.common.logging import get_logger, log_event
from release_radar.db.models import ArtistRecord, ResolutionStatus
from release_radar.db.repository import (
    ReleaseRadarRepository,
    SyncLockConflictError,
    utc_now_iso,
)
from release_radar.ingestion.dedup import deduplicate_music_releases
from release_radar.providers.base import (
    ArtistContext,
    MusicReleaseProvider,
    RawMusicRelease,
)
from release_radar.providers.igdb import IgdbProvider
from release_radar.providers.spotify import SpotifyProvider
from release_radar.providers.tmdb import TmdbProvider

NOT_FOUND_REPROBE_DAYS = 14
SOFT_DEADLINE_BUFFER_MS = 60_000
DEFAULT_MAX_ARTISTS_PER_RUN = 600

logger = get_logger(__name__)


def generate_run_id(now_utc: datetime | None = None) -> str:
    dt = now_utc or datetime.now(UTC)
    stamp = dt.strftime("%Y%m%dT%H%M%SZ")
    suffix = uuid.uuid4().hex[:4]
    return f"run_{stamp}_{suffix}"


def _should_probe_provider(
    status: ResolutionStatus,
    checked_at_iso: str | None,
    now_utc: datetime,
) -> bool:
    if status == "RESOLVED":
        return True
    if status == "UNCHECKED" or not checked_at_iso:
        return True
    try:
        checked_dt = datetime.fromisoformat(checked_at_iso.replace("Z", "+00:00"))
        if checked_dt.tzinfo is None:
            checked_dt = checked_dt.replace(tzinfo=UTC)
        return (now_utc - checked_dt) >= timedelta(days=NOT_FOUND_REPROBE_DAYS)
    except ValueError:
        return True


class IngestionOrchestrator:
    """Coordinates distributed locking, multi-provider music ingestion, TV sync, and Games sync."""

    def __init__(
        self,
        *,
        repository: ReleaseRadarRepository,
        user_id: str,
        spotify_provider: SpotifyProvider | None = None,
        music_providers: Sequence[MusicReleaseProvider] = (),
        tmdb_provider: TmdbProvider | None = None,
        igdb_provider: IgdbProvider | None = None,
        startup_warnings: Sequence[str] = (),
        max_artists_per_run: int = DEFAULT_MAX_ARTISTS_PER_RUN,
        lookback_days: int = 14,
        today_fn: Callable[[], date] = lambda: datetime.now(UTC).date(),
        now_utc_fn: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._repo = repository
        self._user_id = user_id
        self._spotify = spotify_provider
        self._music_providers = list(music_providers)
        self._tmdb = tmdb_provider
        self._igdb = igdb_provider
        self._startup_warnings = list(startup_warnings)
        self._max_artists = max_artists_per_run
        self._lookback_days = lookback_days
        self._today_fn = today_fn
        self._now_utc_fn = now_utc_fn

    def run(
        self,
        *,
        trigger: str = "SCHEDULED",
        run_id: str | None = None,
        remaining_time_ms_fn: Callable[[], int] | None = None,
    ) -> dict[str, Any]:
        """Execute a full ingestion run and return summary status + statistics."""
        now_utc = self._now_utc_fn()
        started_at = now_utc.replace(microsecond=0).isoformat().replace("+00:00", "Z")
        effective_run_id = run_id or generate_run_id(now_utc)
        adopted_prelocked = run_id is not None

        try:
            self._repo.acquire_sync_lock(
                self._user_id,
                run_id=effective_run_id,
                trigger=trigger,
                allow_adopt_existing_run_id=adopted_prelocked,
                now_epoch=int(now_utc.timestamp()),
                now_iso=started_at,
            )
        except SyncLockConflictError as exc:
            log_event(
                logger,
                logging.WARNING,
                "Skipping ingestion run because another run holds the sync lock",
                run_id=effective_run_id,
                active_run_id=exc.active_run_id,
                trigger=trigger,
            )
            return {
                "status": "SKIPPED_LOCKED",
                "active_run_id": exc.active_run_id,
                "trigger": trigger,
            }

        warnings: list[str] = list(self._startup_warnings)
        stats: dict[str, Any] = {
            "spotify_artists_total": 0,
            "artists_scanned_this_run": 0,
            "music_releases_upserted": 0,
            "tv_shows_checked": 0,
            "tv_releases_upserted": 0,
            "games_checked": 0,
            "games_releases_upserted": 0,
            "provider_warnings": warnings,
        }

        today = self._today_fn()
        lookback_floor = today - timedelta(days=self._lookback_days)

        try:
            # 1. Discover favourite artists via Spotify (following + top/artists)
            self._sync_spotify_artist_discovery(warnings, started_at)

            # 2. Staleness-ordered multi-source music release detection + deduplication
            self._sync_music_releases(
                lookback_floor=lookback_floor,
                stats=stats,
                warnings=warnings,
                remaining_time_ms_fn=remaining_time_ms_fn,
            )

            # 3. Tracked TV Shows sync via TMDB
            self._sync_tracked_tv(
                lookback_floor=lookback_floor,
                stats=stats,
                warnings=warnings,
            )

            # 4. Tracked Games sync via IGDB
            self._sync_tracked_games(
                lookback_floor=lookback_floor,
                stats=stats,
                warnings=warnings,
            )

            completed_now = self._now_utc_fn()
            completed_iso = (
                completed_now.replace(microsecond=0).isoformat().replace("+00:00", "Z")
            )
            self._repo.complete_sync_run(
                self._user_id,
                run_id=effective_run_id,
                trigger=trigger,
                status="COMPLETED",
                started_at=started_at,
                stats=stats,
                now_epoch=int(completed_now.timestamp()),
                now_iso=completed_iso,
            )
            log_event(
                logger,
                logging.INFO,
                "Ingestion run completed",
                run_id=effective_run_id,
                trigger=trigger,
                stats=stats,
            )
            return {
                "status": "COMPLETED",
                "run_id": effective_run_id,
                "trigger": trigger,
                "started_at": started_at,
                "completed_at": completed_iso,
                "stats": stats,
            }
        except Exception as exc:
            failed_now = self._now_utc_fn()
            failed_iso = (
                failed_now.replace(microsecond=0).isoformat().replace("+00:00", "Z")
            )
            self._repo.complete_sync_run(
                self._user_id,
                run_id=effective_run_id,
                trigger=trigger,
                status="FAILED",
                started_at=started_at,
                stats=stats,
                error_message=str(exc)[:1000],
                now_epoch=int(failed_now.timestamp()),
                now_iso=failed_iso,
            )
            log_event(
                logger,
                logging.ERROR,
                "Ingestion run failed with unhandled exception",
                run_id=effective_run_id,
                trigger=trigger,
                error=str(exc),
            )
            # Re-raise so Lambda's async on_failure SQS DLQ destination receives the failure.
            raise

    def _sync_spotify_artist_discovery(
        self,
        warnings: list[str],
        now_iso: str,
    ) -> None:
        if self._spotify is None:
            warnings.append("Spotify credentials unconfigured; skipping artist discovery.")
            return

        try:
            discovered = self._spotify.discover_favourite_artists()
        except Exception as exc:
            warnings.append(f"Spotify artist discovery failed: {exc}")
            return

        discovered_ids = {a.spotify_id for a in discovered}
        for artist in discovered:
            self._repo.upsert_artist_discovery(
                self._user_id,
                spotify_id=artist.spotify_id,
                artist_name=artist.name,
                normalized_name=artist.normalized_name,
                discovery_sources=artist.discovery_sources,
                genres=artist.genres,
                image_url=artist.image_url,
                is_active=True,
                now_iso=now_iso,
            )

        if discovered_ids:
            existing = self._repo.list_artists(self._user_id, active_only=True)
            for rec in existing:
                if rec.spotify_id not in discovered_ids:
                    self._repo.set_artist_active(
                        self._user_id,
                        rec.spotify_id,
                        is_active=False,
                        now_iso=now_iso,
                    )

    def _sync_music_releases(
        self,
        *,
        lookback_floor: date,
        stats: dict[str, Any],
        warnings: list[str],
        remaining_time_ms_fn: Callable[[], int] | None,
    ) -> None:
        active_artists = self._repo.list_artists(self._user_id, active_only=True)
        stats["spotify_artists_total"] = len(active_artists)
        if not active_artists or not self._music_providers:
            return

        # Sort by staleness (never-synced first, top_short_term boosted, oldest last_synced_at next).
        active_artists.sort(
            key=lambda a: (
                0 if not a.last_synced_at else 1,
                0 if "top_short_term" in a.discovery_sources else 1,
                a.last_synced_at or "",
                a.artist_name.lower(),
            )
        )

        now_utc = self._now_utc_fn()
        scanned_count = 0
        upserted_count = 0
        max_workers = max(1, min(4, len(self._music_providers)))

        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            for artist in active_artists[: self._max_artists]:
                if remaining_time_ms_fn is not None:
                    if remaining_time_ms_fn() <= SOFT_DEADLINE_BUFFER_MS:
                        warnings.append(
                            f"Reached Lambda soft deadline after {scanned_count} artists; "
                            "remaining artists checkpointed for next run."
                        )
                        break

                artist_releases, id_updates = self._scan_single_artist(
                    artist=artist,
                    lookback_floor=lookback_floor,
                    now_utc=now_utc,
                    pool=pool,
                    warnings=warnings,
                )

                if artist_releases:
                    existing = self._repo.list_music_releases_for_artist(
                        self._user_id, artist.spotify_id
                    )
                    deduped = deduplicate_music_releases(
                        artist_releases,
                        existing_releases_by_artist={artist.spotify_id: existing},
                    )
                    now_iso = utc_now_iso()
                    for rel in deduped:
                        self._repo.upsert_release(self._user_id, rel, now_iso=now_iso)
                        upserted_count += 1

                synced_iso = (
                    self._now_utc_fn()
                    .replace(microsecond=0)
                    .isoformat()
                    .replace("+00:00", "Z")
                )
                self._repo.update_artist_sync_state(
                    self._user_id,
                    artist.spotify_id,
                    mbid=id_updates.get("mbid"),
                    mbid_status=id_updates.get("mbid_status"),
                    mbid_checked_at=id_updates.get("mbid_checked_at"),
                    discogs_artist_id=id_updates.get("discogs_artist_id"),
                    discogs_status=id_updates.get("discogs_status"),
                    discogs_checked_at=id_updates.get("discogs_checked_at"),
                    last_synced_at=synced_iso,
                    now_iso=synced_iso,
                )
                scanned_count += 1

        stats["artists_scanned_this_run"] = scanned_count
        stats["music_releases_upserted"] = upserted_count

    def _scan_single_artist(
        self,
        *,
        artist: ArtistRecord,
        lookback_floor: date,
        now_utc: datetime,
        pool: ThreadPoolExecutor,
        warnings: list[str],
    ) -> tuple[list[RawMusicRelease], dict[str, Any]]:
        provider_ids: dict[str, str] = {"Spotify": artist.spotify_id}
        if artist.mbid and artist.mbid_status == "RESOLVED":
            provider_ids["MusicBrainz"] = artist.mbid
        if artist.discogs_artist_id and artist.discogs_status == "RESOLVED":
            provider_ids["Discogs"] = artist.discogs_artist_id
        if artist.bandcamp_feed_url:
            provider_ids["Bandcamp"] = artist.bandcamp_feed_url

        needs_mb_resolve = "MusicBrainz" not in provider_ids and _should_probe_provider(
            artist.mbid_status, artist.mbid_checked_at, now_utc
        )
        needs_discogs_resolve = "Discogs" not in provider_ids and _should_probe_provider(
            artist.discogs_status, artist.discogs_checked_at, now_utc
        )

        collected: list[RawMusicRelease] = []
        id_updates: dict[str, Any] = {}
        known_titles: tuple[str, ...] = ()

        spotify_prov = next(
            (p for p in self._music_providers if p.source_name == "Spotify"), None
        )
        secondary_provs = [
            p for p in self._music_providers if p.source_name != "Spotify"
        ]

        # When secondary providers need initial artist resolution, run Spotify first (~0.1s)
        # so its known album titles can disambiguate homonyms on MusicBrainz & Discogs.
        run_spotify_first = spotify_prov is not None and (
            needs_mb_resolve or needs_discogs_resolve
        )
        if run_spotify_first and spotify_prov is not None:
            base_ctx = ArtistContext(
                spotify_id=artist.spotify_id,
                name=artist.artist_name,
                normalized_name=artist.normalized_name,
                genres=artist.genres,
                provider_ids=dict(provider_ids),
            )
            try:
                collected.extend(
                    spotify_prov.fetch_recent_and_upcoming(
                        base_ctx, artist.spotify_id, lookback_floor
                    )
                )
                if isinstance(spotify_prov, SpotifyProvider):
                    known_titles = spotify_prov.get_known_titles(artist.spotify_id)
            except Exception as exc:
                warnings.append(
                    f"Spotify release fetch failed for '{artist.artist_name}': {exc}"
                )

        ctx = ArtistContext(
            spotify_id=artist.spotify_id,
            name=artist.artist_name,
            normalized_name=artist.normalized_name,
            genres=artist.genres,
            provider_ids=dict(provider_ids),
            known_album_titles=known_titles,
        )

        provs_to_run = (
            secondary_provs
            if run_spotify_first
            else list(self._music_providers)
        )

        def _worker(
            prov: MusicReleaseProvider,
        ) -> tuple[str, str | None, bool, list[RawMusicRelease]]:
            src = prov.source_name
            if src == "MusicBrainz" and "MusicBrainz" not in ctx.provider_ids and not needs_mb_resolve:
                return (src, None, False, [])
            if src == "Discogs" and "Discogs" not in ctx.provider_ids and not needs_discogs_resolve:
                return (src, None, False, [])

            existing_pid = ctx.provider_ids.get(src)
            did_resolve = existing_pid is None
            pid = existing_pid or prov.resolve_artist_id(ctx)
            if not pid:
                return (src, None, did_resolve, [])
            rels = prov.fetch_recent_and_upcoming(ctx, pid, lookback_floor)
            return (src, pid, did_resolve, rels)

        checked_iso = now_utc.replace(microsecond=0).isoformat().replace("+00:00", "Z")
        futures = {pool.submit(_worker, prov): prov for prov in provs_to_run}
        for fut in as_completed(futures):
            prov = futures[fut]
            try:
                src, resolved_pid, did_resolve, rels = fut.result()
                collected.extend(rels)
                if did_resolve:
                    if src == "MusicBrainz":
                        id_updates["mbid"] = resolved_pid
                        id_updates["mbid_status"] = (
                            "RESOLVED" if resolved_pid else "NOT_FOUND"
                        )
                        id_updates["mbid_checked_at"] = checked_iso
                    elif src == "Discogs":
                        id_updates["discogs_artist_id"] = resolved_pid
                        id_updates["discogs_status"] = (
                            "RESOLVED" if resolved_pid else "NOT_FOUND"
                        )
                        id_updates["discogs_checked_at"] = checked_iso
            except Exception as exc:
                warnings.append(
                    f"{prov.source_name} failed for '{artist.artist_name}': {exc}"
                )

        return collected, id_updates

    def _sync_tracked_tv(
        self,
        *,
        lookback_floor: date,
        stats: dict[str, Any],
        warnings: list[str],
    ) -> None:
        tracked_shows = self._repo.list_tracked_tv(self._user_id)
        if not tracked_shows:
            return
        if self._tmdb is None:
            warnings.append(
                f"TMDB API token unconfigured; skipped {len(tracked_shows)} tracked TV shows."
            )
            return

        checked = 0
        upserted = 0
        for show in tracked_shows:
            try:
                refreshed_show, releases, superseded_sks = (
                    self._tmdb.fetch_show_and_releases(show.tmdb_id, lookback_floor)
                )
                now_iso = utc_now_iso()
                self._repo.put_tracked_tv(self._user_id, refreshed_show, now_iso=now_iso)
                for rel in releases:
                    self._repo.upsert_release(self._user_id, rel, now_iso=now_iso)
                    upserted += 1
                if superseded_sks:
                    self._repo.delete_releases_by_sks(self._user_id, superseded_sks)
                checked += 1
            except Exception as exc:
                warnings.append(f"TMDB sync failed for '{show.title}' ({show.tmdb_id}): {exc}")

        stats["tv_shows_checked"] = checked
        stats["tv_releases_upserted"] = upserted

    def _sync_tracked_games(
        self,
        *,
        lookback_floor: date,
        stats: dict[str, Any],
        warnings: list[str],
    ) -> None:
        tracked_games = self._repo.list_tracked_games(self._user_id)
        igdb_backed = [
            g for g in tracked_games if g.igdb_id > 0 and g.release_status != "MANUAL"
        ]
        if not igdb_backed:
            return
        if self._igdb is None:
            warnings.append(
                f"IGDB credentials unconfigured; skipped {len(igdb_backed)} tracked games."
            )
            return

        try:
            refreshed_games, releases = self._igdb.fetch_games_and_releases(
                [g.igdb_id for g in igdb_backed],
                lookback_floor,
            )
            now_iso = utc_now_iso()
            for game in refreshed_games:
                self._repo.put_tracked_game(self._user_id, game, now_iso=now_iso)
            for rel in releases:
                self._repo.upsert_release(self._user_id, rel, now_iso=now_iso)
            stats["games_checked"] = len(refreshed_games)
            stats["games_releases_upserted"] = len(releases)
        except Exception as exc:
            warnings.append(f"IGDB sync failed: {exc}")
