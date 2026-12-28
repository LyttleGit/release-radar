"""Single-table DynamoDB repository for Release Radar (zero Scan operations)."""

from __future__ import annotations

import time
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from release_radar.db.models import (
    VALID_CATEGORIES,
    ArtistRecord,
    CanonicalRelease,
    ResolutionStatus,
    TrackedGame,
    TrackedTvShow,
)
from release_radar.db.serde import deserialize_item, serialize_map, to_attr

AUDIT_RUN_TTL_SECONDS = 30 * 24 * 3600  # 30 days


class RepositoryError(RuntimeError):
    """Base repository exception."""


class ReleaseNotFoundError(RepositoryError):
    """Raised when updating a release card that does not exist."""


class SyncLockConflictError(RepositoryError):
    """Raised when a sync lock is already held by an active ingestion run."""

    def __init__(self, message: str, *, active_run_id: str | None = None) -> None:
        super().__init__(message)
        self.active_run_id = active_run_id


def _create_default_ddb_client(region_name: str) -> Any:
    import boto3

    return boto3.client("dynamodb", region_name=region_name)


def _error_code(exc: BaseException) -> str:
    resp = getattr(exc, "response", None)
    if isinstance(resp, dict):
        err = resp.get("Error")
        if isinstance(err, dict):
            return str(err.get("Code") or "")
    return ""


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 `Z` format."""
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class ReleaseRadarRepository:
    """Encapsulates all single-table DynamoDB queries and idempotent mutations."""

    def __init__(
        self,
        table_name: str,
        *,
        region_name: str = "eu-west-2",
        ddb_client: Any | None = None,
    ) -> None:
        self._table_name = table_name
        self._region_name = region_name
        self._client = ddb_client

    @property
    def table_name(self) -> str:
        return self._table_name

    def _ddb(self) -> Any:
        if self._client is None:
            self._client = _create_default_ddb_client(self._region_name)
        return self._client

    @staticmethod
    def user_pk(user_id: str) -> str:
        return f"USER#{user_id}"

    # ------------------------------------------------------------------
    # Timeline & Release Operations (Access Patterns 1, 2, 3, 4)
    # ------------------------------------------------------------------

    def query_timeline(
        self,
        user_id: str,
        *,
        floor_sort_date: str,
        category: str = "ALL",
    ) -> list[CanonicalRelease]:
        """Query chronological releases from GSI1 (ALL) or GSI2 (category-filtered)."""
        cat = category.upper().strip()
        if cat == "ALL":
            index_name = "GSI1"
            pk_name, sk_name = "GSI1PK", "GSI1SK"
            pk_val = f"USER#{user_id}#FEED"
        elif cat in VALID_CATEGORIES:
            index_name = "GSI2"
            pk_name, sk_name = "GSI2PK", "GSI2SK"
            pk_val = f"USER#{user_id}#CAT#{cat}"
        else:
            raise ValueError(f"Unsupported category filter: {category}")

        items = self._query_all(
            IndexName=index_name,
            KeyConditionExpression="#pk = :pk AND #sk >= :floor",
            ExpressionAttributeNames={"#pk": pk_name, "#sk": sk_name},
            ExpressionAttributeValues=serialize_map({":pk": pk_val, ":floor": floor_sort_date}),
        )
        return [CanonicalRelease.from_item(it) for it in items]

    def get_release(
        self,
        user_id: str,
        category: str,
        canonical_id: str,
    ) -> CanonicalRelease | None:
        resp = self._ddb().get_item(
            TableName=self._table_name,
            Key=serialize_map(
                {
                    "PK": self.user_pk(user_id),
                    "SK": f"RELEASE#{category.upper()}#{canonical_id}",
                }
            ),
        )
        item = deserialize_item(resp.get("Item"))
        return CanonicalRelease.from_item(item) if item else None

    def upsert_release(
        self,
        user_id: str,
        release: CanonicalRelease,
        *,
        now_iso: str | None = None,
    ) -> None:
        """Idempotently upsert a CanonicalRelease while preserving user seen/dismissed state."""
        ts = now_iso or utc_now_iso()
        pk = self.user_pk(user_id)
        sk = release.sk
        gsi1pk = f"USER#{user_id}#FEED"
        gsi1sk = f"{release.sort_date}#{release.category}#{release.canonical_id}"
        gsi2pk = f"USER#{user_id}#CAT#{release.category}"
        gsi2sk = f"{release.sort_date}#{release.canonical_id}"

        self._ddb().update_item(
            TableName=self._table_name,
            Key=serialize_map({"PK": pk, "SK": sk}),
            UpdateExpression=(
                "SET "
                "GSI1PK = :gsi1pk, "
                "GSI1SK = :gsi1sk, "
                "GSI2PK = :gsi2pk, "
                "GSI2SK = :gsi2sk, "
                "entity_type = :etype, "
                "release_id = :rid, "
                "category = :cat, "
                "release_subtype = :subtype, "
                "title = :title, "
                "subtitle = :subtitle, "
                "parent_ref = :pref, "
                "release_date = :rdate, "
                "sort_date = :sdate, "
                "date_precision = :dprec, "
                "artwork_url = :art, "
                "external_url = :url, "
                "#sources = :sources, "
                "source_refs = :srefs, "
                "barcode = :barcode, "
                "updated_at = :now, "
                "first_detected_at = if_not_exists(first_detected_at, :now), "
                "is_seen = if_not_exists(is_seen, :false), "
                "is_dismissed = if_not_exists(is_dismissed, :false), "
                "seen_at = if_not_exists(seen_at, :null), "
                "dismissed_at = if_not_exists(dismissed_at, :null)"
            ),
            ExpressionAttributeNames={"#sources": "sources"},
            ExpressionAttributeValues=serialize_map(
                {
                    ":gsi1pk": gsi1pk,
                    ":gsi1sk": gsi1sk,
                    ":gsi2pk": gsi2pk,
                    ":gsi2sk": gsi2sk,
                    ":etype": "RELEASE",
                    ":rid": release.release_id,
                    ":cat": release.category,
                    ":subtype": release.release_subtype,
                    ":title": release.title,
                    ":subtitle": release.subtitle,
                    ":pref": release.parent_ref,
                    ":rdate": release.release_date,
                    ":sdate": release.sort_date,
                    ":dprec": release.date_precision,
                    ":art": release.artwork_url,
                    ":url": release.external_url,
                    ":sources": release.sources,
                    ":srefs": release.source_refs,
                    ":barcode": release.barcode,
                    ":now": ts,
                    ":false": False,
                    ":null": None,
                }
            ),
        )

    def update_release_user_state(
        self,
        user_id: str,
        category: str,
        canonical_id: str,
        *,
        is_seen: bool | None = None,
        is_dismissed: bool | None = None,
        now_iso: str | None = None,
    ) -> dict[str, Any]:
        """Toggle `is_seen` and/or `is_dismissed` on an existing release item."""
        if is_seen is None and is_dismissed is None:
            raise ValueError("At least one of is_seen or is_dismissed must be provided")

        ts = now_iso or utc_now_iso()
        set_clauses = ["updated_at = :now"]
        values: dict[str, Any] = {":now": ts}

        if is_seen is not None:
            set_clauses.append("is_seen = :is_seen")
            set_clauses.append("seen_at = :seen_at")
            values[":is_seen"] = bool(is_seen)
            values[":seen_at"] = ts if is_seen else None

        if is_dismissed is not None:
            set_clauses.append("is_dismissed = :is_dismissed")
            set_clauses.append("dismissed_at = :dismissed_at")
            values[":is_dismissed"] = bool(is_dismissed)
            values[":dismissed_at"] = ts if is_dismissed else None

        sk = f"RELEASE#{category.upper()}#{canonical_id}"
        try:
            resp = self._ddb().update_item(
                TableName=self._table_name,
                Key=serialize_map({"PK": self.user_pk(user_id), "SK": sk}),
                UpdateExpression="SET " + ", ".join(set_clauses),
                ConditionExpression="attribute_exists(PK)",
                ExpressionAttributeValues=serialize_map(values),
                ReturnValues="ALL_NEW",
            )
        except Exception as exc:
            if _error_code(exc) == "ConditionalCheckFailedException":
                raise ReleaseNotFoundError(
                    f"Release {category.upper()}~{canonical_id} not found"
                ) from exc
            raise

        updated = deserialize_item(resp.get("Attributes")) or {}
        return {
            "release_id": updated.get("release_id") or f"{category.upper()}~{canonical_id}",
            "is_seen": bool(updated.get("is_seen", False)),
            "seen_at": updated.get("seen_at"),
            "is_dismissed": bool(updated.get("is_dismissed", False)),
            "dismissed_at": updated.get("dismissed_at"),
        }

    def list_releases_by_prefix(
        self,
        user_id: str,
        category: str,
        canonical_prefix: str,
    ) -> list[CanonicalRelease]:
        sk_prefix = f"RELEASE#{category.upper()}#{canonical_prefix}"
        items = self._query_all(
            KeyConditionExpression="PK = :pk AND begins_with(SK, :sk_prefix)",
            ExpressionAttributeValues=serialize_map(
                {":pk": self.user_pk(user_id), ":sk_prefix": sk_prefix}
            ),
        )
        return [CanonicalRelease.from_item(it) for it in items]

    def list_music_releases_for_artist(
        self,
        user_id: str,
        spotify_artist_id: str,
    ) -> list[CanonicalRelease]:
        """Return existing MUSIC releases for a specific Spotify artist (for Dec/Jan SK stability)."""
        parent_ref = f"ARTIST#SPOTIFY#{spotify_artist_id}"
        items = self._query_all(
            KeyConditionExpression="PK = :pk AND begins_with(SK, :sk_prefix)",
            FilterExpression="parent_ref = :pref",
            ExpressionAttributeValues=serialize_map(
                {
                    ":pk": self.user_pk(user_id),
                    ":sk_prefix": "RELEASE#MUSIC#",
                    ":pref": parent_ref,
                }
            ),
        )
        return [CanonicalRelease.from_item(it) for it in items]

    def delete_releases_by_sks(self, user_id: str, sks: Sequence[str]) -> int:
        """Batch-delete specific release SKs under a user's partition."""
        if not sks:
            return 0
        pk = self.user_pk(user_id)
        requests = [
            {"DeleteRequest": {"Key": serialize_map({"PK": pk, "SK": sk})}} for sk in sks
        ]
        self._batch_write(requests)
        return len(sks)

    # ------------------------------------------------------------------
    # Artist Operations (Access Pattern 5)
    # ------------------------------------------------------------------

    def list_artists(self, user_id: str, *, active_only: bool = False) -> list[ArtistRecord]:
        items = self._query_all(
            KeyConditionExpression="PK = :pk AND begins_with(SK, :sk_prefix)",
            ExpressionAttributeValues=serialize_map(
                {":pk": self.user_pk(user_id), ":sk_prefix": "ARTIST#SPOTIFY#"}
            ),
        )
        records = [ArtistRecord.from_item(it) for it in items]
        if active_only:
            records = [r for r in records if r.is_active]
        return records

    def upsert_artist_discovery(
        self,
        user_id: str,
        *,
        spotify_id: str,
        artist_name: str,
        normalized_name: str,
        discovery_sources: list[str],
        genres: list[str],
        image_url: str | None,
        is_active: bool = True,
        now_iso: str | None = None,
    ) -> None:
        """Upsert Spotify-discovered artist metadata while preserving cached MBID/Discogs IDs."""
        ts = now_iso or utc_now_iso()
        self._ddb().update_item(
            TableName=self._table_name,
            Key=serialize_map(
                {
                    "PK": self.user_pk(user_id),
                    "SK": f"ARTIST#SPOTIFY#{spotify_id}",
                }
            ),
            UpdateExpression=(
                "SET "
                "entity_type = :etype, "
                "spotify_id = :sid, "
                "artist_name = :name, "
                "normalized_name = :norm, "
                "discovery_sources = :dsources, "
                "genres = :genres, "
                "image_url = :img, "
                "is_active = :active, "
                "updated_at = :now, "
                "mbid = if_not_exists(mbid, :null), "
                "mbid_status = if_not_exists(mbid_status, :unchecked), "
                "mbid_checked_at = if_not_exists(mbid_checked_at, :null), "
                "discogs_artist_id = if_not_exists(discogs_artist_id, :null), "
                "discogs_status = if_not_exists(discogs_status, :unchecked), "
                "discogs_checked_at = if_not_exists(discogs_checked_at, :null), "
                "last_synced_at = if_not_exists(last_synced_at, :null)"
            ),
            ExpressionAttributeValues=serialize_map(
                {
                    ":etype": "ARTIST",
                    ":sid": spotify_id,
                    ":name": artist_name,
                    ":norm": normalized_name,
                    ":dsources": discovery_sources,
                    ":genres": genres,
                    ":img": image_url,
                    ":active": is_active,
                    ":now": ts,
                    ":unchecked": "UNCHECKED",
                    ":null": None,
                }
            ),
        )

    def set_artist_active(
        self,
        user_id: str,
        spotify_id: str,
        *,
        is_active: bool,
        now_iso: str | None = None,
    ) -> None:
        ts = now_iso or utc_now_iso()
        self._ddb().update_item(
            TableName=self._table_name,
            Key=serialize_map(
                {"PK": self.user_pk(user_id), "SK": f"ARTIST#SPOTIFY#{spotify_id}"}
            ),
            UpdateExpression="SET is_active = :active, updated_at = :now",
            ExpressionAttributeValues=serialize_map({":active": is_active, ":now": ts}),
        )

    def update_artist_sync_state(
        self,
        user_id: str,
        spotify_id: str,
        *,
        mbid: str | None = None,
        mbid_status: ResolutionStatus | None = None,
        mbid_checked_at: str | None = None,
        discogs_artist_id: str | None = None,
        discogs_status: ResolutionStatus | None = None,
        discogs_checked_at: str | None = None,
        last_synced_at: str | None = None,
        now_iso: str | None = None,
    ) -> None:
        """Persist resolved cross-provider IDs and last_synced_at timestamp on an ARTIST row."""
        ts = now_iso or utc_now_iso()
        clauses = ["updated_at = :now"]
        values: dict[str, Any] = {":now": ts}

        if mbid_status is not None:
            clauses.append("mbid = :mbid")
            clauses.append("mbid_status = :mbid_status")
            clauses.append("mbid_checked_at = :mbid_checked_at")
            values[":mbid"] = mbid
            values[":mbid_status"] = mbid_status
            values[":mbid_checked_at"] = mbid_checked_at or ts

        if discogs_status is not None:
            clauses.append("discogs_artist_id = :discogs_id")
            clauses.append("discogs_status = :discogs_status")
            clauses.append("discogs_checked_at = :discogs_checked_at")
            values[":discogs_id"] = discogs_artist_id
            values[":discogs_status"] = discogs_status
            values[":discogs_checked_at"] = discogs_checked_at or ts

        if last_synced_at is not None:
            clauses.append("last_synced_at = :last_synced")
            values[":last_synced"] = last_synced_at

        self._ddb().update_item(
            TableName=self._table_name,
            Key=serialize_map(
                {"PK": self.user_pk(user_id), "SK": f"ARTIST#SPOTIFY#{spotify_id}"}
            ),
            UpdateExpression="SET " + ", ".join(clauses),
            ExpressionAttributeValues=serialize_map(values),
        )

    # ------------------------------------------------------------------
    # Tracked TV Show Operations (Access Patterns 6, 8)
    # ------------------------------------------------------------------

    def list_tracked_tv(self, user_id: str) -> list[TrackedTvShow]:
        items = self._query_all(
            KeyConditionExpression="PK = :pk AND begins_with(SK, :sk_prefix)",
            ExpressionAttributeValues=serialize_map(
                {":pk": self.user_pk(user_id), ":sk_prefix": "TRACKED#TV#TMDB#"}
            ),
        )
        shows = [TrackedTvShow.from_item(it) for it in items]
        shows.sort(key=lambda s: s.title.lower())
        return shows

    def get_tracked_tv(self, user_id: str, tmdb_id: int) -> TrackedTvShow | None:
        resp = self._ddb().get_item(
            TableName=self._table_name,
            Key=serialize_map(
                {
                    "PK": self.user_pk(user_id),
                    "SK": f"TRACKED#TV#TMDB#{tmdb_id}",
                }
            ),
        )
        item = deserialize_item(resp.get("Item"))
        return TrackedTvShow.from_item(item) if item else None

    def put_tracked_tv(
        self,
        user_id: str,
        show: TrackedTvShow,
        *,
        now_iso: str | None = None,
    ) -> TrackedTvShow:
        ts = now_iso or utc_now_iso()
        added_at = show.added_at or ts
        last_synced = show.last_synced_at or ts
        self._ddb().update_item(
            TableName=self._table_name,
            Key=serialize_map(
                {
                    "PK": self.user_pk(user_id),
                    "SK": f"TRACKED#TV#TMDB#{show.tmdb_id}",
                }
            ),
            UpdateExpression=(
                "SET "
                "entity_type = :etype, "
                "category = :cat, "
                "tmdb_id = :tid, "
                "title = :title, "
                "poster_url = :poster, "
                "show_status = :status, "
                "first_air_date = :fad, "
                "latest_season_number = :lsn, "
                "added_at = if_not_exists(added_at, :added), "
                "last_synced_at = :synced"
            ),
            ExpressionAttributeValues=serialize_map(
                {
                    ":etype": "TRACKED_TV",
                    ":cat": "TV",
                    ":tid": show.tmdb_id,
                    ":title": show.title,
                    ":poster": show.poster_url,
                    ":status": show.show_status,
                    ":fad": show.first_air_date,
                    ":lsn": show.latest_season_number,
                    ":added": added_at,
                    ":synced": last_synced,
                }
            ),
        )
        return self.get_tracked_tv(user_id, show.tmdb_id) or show

    def delete_tracked_tv(self, user_id: str, tmdb_id: int) -> int:
        """Delete a tracked TV show and purge its associated `RELEASE#TV#TMDB_<id>_*` items."""
        self._ddb().delete_item(
            TableName=self._table_name,
            Key=serialize_map(
                {
                    "PK": self.user_pk(user_id),
                    "SK": f"TRACKED#TV#TMDB#{tmdb_id}",
                }
            ),
        )
        releases = self.list_releases_by_prefix(user_id, "TV", f"TMDB_{tmdb_id}_")
        return self.delete_releases_by_sks(user_id, [r.sk for r in releases])

    # ------------------------------------------------------------------
    # Tracked Game Operations (Access Patterns 7, 8)
    # ------------------------------------------------------------------

    def list_tracked_games(self, user_id: str) -> list[TrackedGame]:
        items = self._query_all(
            KeyConditionExpression="PK = :pk AND begins_with(SK, :sk_prefix)",
            ExpressionAttributeValues=serialize_map(
                {":pk": self.user_pk(user_id), ":sk_prefix": "TRACKED#GAMES#IGDB#"}
            ),
        )
        games = [TrackedGame.from_item(it) for it in items]
        games.sort(key=lambda g: g.title.lower())
        return games

    def get_tracked_game(self, user_id: str, igdb_id: int) -> TrackedGame | None:
        resp = self._ddb().get_item(
            TableName=self._table_name,
            Key=serialize_map(
                {
                    "PK": self.user_pk(user_id),
                    "SK": f"TRACKED#GAMES#IGDB#{igdb_id}",
                }
            ),
        )
        item = deserialize_item(resp.get("Item"))
        return TrackedGame.from_item(item) if item else None

    def put_tracked_game(
        self,
        user_id: str,
        game: TrackedGame,
        *,
        now_iso: str | None = None,
    ) -> TrackedGame:
        ts = now_iso or utc_now_iso()
        added_at = game.added_at or ts
        last_synced = game.last_synced_at or ts
        self._ddb().update_item(
            TableName=self._table_name,
            Key=serialize_map(
                {
                    "PK": self.user_pk(user_id),
                    "SK": f"TRACKED#GAMES#IGDB#{game.igdb_id}",
                }
            ),
            UpdateExpression=(
                "SET "
                "entity_type = :etype, "
                "category = :cat, "
                "igdb_id = :gid, "
                "title = :title, "
                "cover_url = :cover, "
                "platforms = :platforms, "
                "release_status = :rstatus, "
                "release_date = :rdate, "
                "added_at = if_not_exists(added_at, :added), "
                "last_synced_at = :synced"
            ),
            ExpressionAttributeValues=serialize_map(
                {
                    ":etype": "TRACKED_GAME",
                    ":cat": "GAMES",
                    ":gid": game.igdb_id,
                    ":title": game.title,
                    ":cover": game.cover_url,
                    ":platforms": game.platforms,
                    ":rstatus": game.release_status,
                    ":rdate": game.release_date,
                    ":added": added_at,
                    ":synced": last_synced,
                }
            ),
        )
        return self.get_tracked_game(user_id, game.igdb_id) or game

    def delete_tracked_game(self, user_id: str, igdb_id: int) -> int:
        """Delete a tracked Game and purge its associated `RELEASE#GAMES#IGDB_<id>` items."""
        self._ddb().delete_item(
            TableName=self._table_name,
            Key=serialize_map(
                {
                    "PK": self.user_pk(user_id),
                    "SK": f"TRACKED#GAMES#IGDB#{igdb_id}",
                }
            ),
        )
        exact = self.get_release(user_id, "GAMES", f"IGDB_{igdb_id}")
        prefixed = self.list_releases_by_prefix(user_id, "GAMES", f"IGDB_{igdb_id}_")
        sks = {r.sk for r in prefixed}
        if exact is not None:
            sks.add(exact.sk)
        return self.delete_releases_by_sks(user_id, sorted(sks))

    # ------------------------------------------------------------------
    # Sync Lock, Status & Token Cache (Access Patterns 9, 10)
    # ------------------------------------------------------------------

    def get_sync_status(self, user_id: str) -> dict[str, Any] | None:
        resp = self._ddb().get_item(
            TableName=self._table_name,
            Key=serialize_map({"PK": self.user_pk(user_id), "SK": "SYNC#STATUS"}),
        )
        return deserialize_item(resp.get("Item"))

    def acquire_sync_lock(
        self,
        user_id: str,
        *,
        run_id: str,
        trigger: str,
        lock_ttl_seconds: int = 900,
        allow_adopt_existing_run_id: bool = False,
        now_epoch: int | None = None,
        now_iso: str | None = None,
    ) -> dict[str, Any]:
        """Atomically acquire (or adopt) the distributed `SYNC#STATUS` lock."""
        epoch = now_epoch if now_epoch is not None else int(time.time())
        ts = now_iso or utc_now_iso()
        expires_at = epoch + lock_ttl_seconds

        cond = "attribute_not_exists(#st) OR #st <> :running OR lock_expires_at < :now"
        values: dict[str, Any] = {
            ":etype": "SYNC_STATUS",
            ":running": "RUNNING",
            ":run_id": run_id,
            ":trigger": trigger,
            ":expires": expires_at,
            ":started": ts,
            ":now": epoch,
        }
        if allow_adopt_existing_run_id:
            cond = f"{cond} OR active_run_id = :run_id"

        try:
            resp = self._ddb().update_item(
                TableName=self._table_name,
                Key=serialize_map({"PK": self.user_pk(user_id), "SK": "SYNC#STATUS"}),
                UpdateExpression=(
                    "SET "
                    "entity_type = :etype, "
                    "#st = :running, "
                    "active_run_id = :run_id, "
                    "#tr = :trigger, "
                    "lock_expires_at = :expires, "
                    "started_at = :started"
                ),
                ConditionExpression=cond,
                ExpressionAttributeNames={"#st": "status", "#tr": "trigger"},
                ExpressionAttributeValues=serialize_map(values),
                ReturnValues="ALL_NEW",
            )
            return deserialize_item(resp.get("Attributes")) or {}
        except Exception as exc:
            if _error_code(exc) == "ConditionalCheckFailedException":
                existing = self.get_sync_status(user_id) or {}
                raise SyncLockConflictError(
                    "An ingestion run is already in progress.",
                    active_run_id=existing.get("active_run_id"),
                ) from exc
            raise

    def complete_sync_run(
        self,
        user_id: str,
        *,
        run_id: str,
        trigger: str,
        status: str,
        started_at: str,
        stats: dict[str, Any],
        error_message: str | None = None,
        now_epoch: int | None = None,
        now_iso: str | None = None,
    ) -> dict[str, Any]:
        """Release the sync lock, update SYNC#STATUS, and write a 30-day TTL SYNC#RUN audit entry."""
        epoch = now_epoch if now_epoch is not None else int(time.time())
        completed_at = now_iso or utc_now_iso()
        pk = self.user_pk(user_id)

        resp = self._ddb().update_item(
            TableName=self._table_name,
            Key=serialize_map({"PK": pk, "SK": "SYNC#STATUS"}),
            UpdateExpression=(
                "SET "
                "entity_type = :etype, "
                "#st = :status, "
                "active_run_id = :run_id, "
                "#tr = :trigger, "
                "lock_expires_at = :zero, "
                "started_at = :started, "
                "completed_at = :completed, "
                "stats = :stats, "
                "last_error = :err"
            ),
            ExpressionAttributeNames={"#st": "status", "#tr": "trigger"},
            ExpressionAttributeValues=serialize_map(
                {
                    ":etype": "SYNC_STATUS",
                    ":status": status,
                    ":run_id": run_id,
                    ":trigger": trigger,
                    ":zero": 0,
                    ":started": started_at,
                    ":completed": completed_at,
                    ":stats": stats,
                    ":err": error_message,
                }
            ),
            ReturnValues="ALL_NEW",
        )

        audit_item = {
            "PK": pk,
            "SK": f"SYNC#RUN#{started_at}#{run_id}",
            "entity_type": "SYNC_RUN",
            "run_id": run_id,
            "trigger": trigger,
            "status": status,
            "started_at": started_at,
            "completed_at": completed_at,
            "stats": stats,
            "last_error": error_message,
            "ttl": epoch + AUDIT_RUN_TTL_SECONDS,
        }
        self._ddb().put_item(
            TableName=self._table_name,
            Item=serialize_map(audit_item),
        )
        return deserialize_item(resp.get("Attributes")) or {}

    def get_cached_token(
        self,
        user_id: str,
        provider_key: str,
        *,
        now_epoch: int | None = None,
    ) -> str | None:
        """Read a cached OAuth Bearer token (e.g. `CACHE#TOKEN#IGDB`) if still valid."""
        epoch = now_epoch if now_epoch is not None else int(time.time())
        resp = self._ddb().get_item(
            TableName=self._table_name,
            Key=serialize_map(
                {
                    "PK": self.user_pk(user_id),
                    "SK": f"CACHE#TOKEN#{provider_key.upper()}",
                }
            ),
        )
        item = deserialize_item(resp.get("Item"))
        if not item:
            return None
        expires_at = int(item.get("expires_at") or 0)
        token = item.get("access_token")
        if not token or expires_at <= epoch + 60:
            return None
        return str(token)

    def put_cached_token(
        self,
        user_id: str,
        provider_key: str,
        *,
        access_token: str,
        expires_at_epoch: int,
    ) -> None:
        """Cache an OAuth Bearer token with DynamoDB TTL (`expires_at - 300`)."""
        ttl_val = max(0, int(expires_at_epoch) - 300)
        self._ddb().put_item(
            TableName=self._table_name,
            Item=serialize_map(
                {
                    "PK": self.user_pk(user_id),
                    "SK": f"CACHE#TOKEN#{provider_key.upper()}",
                    "entity_type": "TOKEN_CACHE",
                    "access_token": access_token,
                    "expires_at": int(expires_at_epoch),
                    "ttl": ttl_val,
                }
            ),
        )

    # ------------------------------------------------------------------
    # Internal Pagination & Batch Helpers
    # ------------------------------------------------------------------

    def _query_all(self, **kwargs: Any) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        exclusive_start_key: dict[str, Any] | None = None
        while True:
            req = {"TableName": self._table_name, **kwargs}
            if exclusive_start_key is not None:
                req["ExclusiveStartKey"] = exclusive_start_key
            resp = self._ddb().query(**req)
            for raw_item in resp.get("Items", []):
                parsed = deserialize_item(raw_item)
                if parsed is not None:
                    results.append(parsed)
            exclusive_start_key = resp.get("LastEvaluatedKey")
            if not exclusive_start_key:
                break
        return results

    def _batch_write(self, requests: list[dict[str, Any]]) -> None:
        for idx in range(0, len(requests), 25):
            pending = requests[idx : idx + 25]
            attempt = 0
            while pending:
                resp = self._ddb().batch_write_item(RequestItems={self._table_name: pending})
                unprocessed = resp.get("UnprocessedItems", {}).get(self._table_name, [])
                if not unprocessed:
                    break
                attempt += 1
                if attempt > 5:
                    raise RepositoryError(
                        f"Failed to process {len(unprocessed)} batch items after 5 retries"
                    )
                time.sleep(0.05 * (2**attempt))
                pending = unprocessed
                _ = to_attr  # keep serde imported cleanly
