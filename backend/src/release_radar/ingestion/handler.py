"""AWS Lambda entrypoint for daily EventBridge Scheduler & Force Refresh ingestion."""

from __future__ import annotations

from typing import Any

from release_radar.common.config import AppConfig
from release_radar.common.ssm import SsmSecretStore
from release_radar.db.repository import ReleaseRadarRepository
from release_radar.ingestion.orchestrator import IngestionOrchestrator
from release_radar.providers.bandcamp_rss import BandcampRssProvider
from release_radar.providers.base import MusicReleaseProvider
from release_radar.providers.discogs import DiscogsProvider
from release_radar.providers.igdb import IgdbProvider
from release_radar.providers.musicbrainz import MusicBrainzProvider
from release_radar.providers.spotify import SpotifyProvider
from release_radar.providers.tmdb import TmdbProvider

INGESTION_SECRET_PATHS: tuple[str, ...] = (
    "spotify/client_id",
    "spotify/client_secret",
    "spotify/refresh_token",
    "discogs/personal_access_token",
    "tmdb/api_read_token",
    "igdb/twitch_client_id",
    "igdb/twitch_client_secret",
)


def build_orchestrator(
    *,
    config: AppConfig | None = None,
    repository: ReleaseRadarRepository | None = None,
    ssm_store: SsmSecretStore | None = None,
) -> IngestionOrchestrator:
    """Construct an `IngestionOrchestrator` wired to DynamoDB, SSM, and configured providers."""
    cfg = config or AppConfig.from_env()
    if not cfg.owner_user_id:
        raise RuntimeError("OWNER_USER_ID environment variable is required for ingestion")

    repo = repository or ReleaseRadarRepository(
        cfg.table_name, region_name=cfg.aws_region
    )
    ssm = ssm_store or SsmSecretStore(cfg.ssm_prefix, region_name=cfg.aws_region)
    secrets = ssm.get_secrets(INGESTION_SECRET_PATHS)

    startup_warnings: list[str] = []
    music_providers: list[MusicReleaseProvider] = []

    spotify_provider: SpotifyProvider | None = None
    sp_id = secrets.get("spotify/client_id")
    sp_secret = secrets.get("spotify/client_secret")
    sp_refresh = secrets.get("spotify/refresh_token")
    if sp_id and sp_secret and sp_refresh:
        spotify_provider = SpotifyProvider(
            client_id=sp_id,
            client_secret=sp_secret,
            refresh_token=sp_refresh,
            user_agent=cfg.http_user_agent,
            on_refresh_token_rotated=ssm.put_spotify_refresh_token,
        )
        music_providers.append(spotify_provider)

    music_providers.append(MusicBrainzProvider(user_agent=cfg.http_user_agent))

    discogs_pat = secrets.get("discogs/personal_access_token")
    if discogs_pat:
        music_providers.append(
            DiscogsProvider(
                personal_access_token=discogs_pat,
                user_agent=cfg.http_user_agent,
            )
        )
    else:
        startup_warnings.append("Discogs PAT unconfigured; skipping Discogs source.")

    # Extensible Bandcamp RSS provider (no-ops unless an artist has bandcamp_feed_url set).
    music_providers.append(BandcampRssProvider(user_agent=cfg.http_user_agent))

    tmdb_provider: TmdbProvider | None = None
    tmdb_token = secrets.get("tmdb/api_read_token")
    if tmdb_token:
        tmdb_provider = TmdbProvider(
            api_read_token=tmdb_token,
            user_agent=cfg.http_user_agent,
        )

    igdb_provider: IgdbProvider | None = None
    igdb_id = secrets.get("igdb/twitch_client_id")
    igdb_secret = secrets.get("igdb/twitch_client_secret")
    if igdb_id and igdb_secret:
        igdb_provider = IgdbProvider(
            twitch_client_id=igdb_id,
            twitch_client_secret=igdb_secret,
            user_agent=cfg.http_user_agent,
            token_cache_getter=lambda: repo.get_cached_token(cfg.owner_user_id, "IGDB"),
            token_cache_setter=lambda tok, exp: repo.put_cached_token(
                cfg.owner_user_id,
                "IGDB",
                access_token=tok,
                expires_at_epoch=exp,
            ),
        )

    return IngestionOrchestrator(
        repository=repo,
        user_id=cfg.owner_user_id,
        spotify_provider=spotify_provider,
        music_providers=music_providers,
        tmdb_provider=tmdb_provider,
        igdb_provider=igdb_provider,
        startup_warnings=startup_warnings,
    )


def lambda_handler(event: dict[str, Any] | None, context: Any) -> dict[str, Any]:
    """Lambda entrypoint invoked by EventBridge Scheduler or async Force Refresh."""
    payload = event if isinstance(event, dict) else {}
    trigger = str(payload.get("trigger") or "SCHEDULED").upper()
    run_id = payload.get("run_id")

    remaining_fn = getattr(context, "get_remaining_time_in_millis", None)
    orchestrator = build_orchestrator()
    return orchestrator.run(
        trigger=trigger,
        run_id=str(run_id) if run_id else None,
        remaining_time_ms_fn=remaining_fn if callable(remaining_fn) else None,
    )
