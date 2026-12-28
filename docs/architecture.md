# Release Radar — Detailed Architecture Specification

This document specifies the **DynamoDB single-table data model**, **HTTP API route contract**, **pluggable provider architecture**, **external API rate-limiting strategy**, and **multi-source music deduplication algorithm** for Release Radar.

---

## 1. Security, Identity & Secrets Architecture

### 1.1 Single-User Cognito Boundary
- **Amazon Cognito User Pool** is provisioned with `allow_admin_create_user_only = true` (self-registration disabled) and MFA optional/configurable.
- An App Client configured for **USER_SRP_AUTH** + **REFRESH_TOKEN_AUTH** (no client secret exposed in the browser) issues OIDC `id_token` and `access_token` JWTs.
- **Amazon API Gateway (HTTP API v2)** validates the `Authorization: Bearer <jwt>` header at the edge using a native **JWT Authorizer** bound to the Cognito issuer URL and App Client audience. Unauthorized requests never invoke Lambda.
- All user records in DynamoDB are partitioned under `USER#<cognito_sub>` (where `<cognito_sub>` is extracted from `event.requestContext.authorizer.jwt.claims.sub` on API calls, and passed via environment variable `OWNER_USER_ID` for scheduled EventBridge runs).

### 1.2 AWS SSM Parameter Store (`SecureString`) Layout
To maintain **£0.00/month** secrets storage cost, all credentials use Standard-tier **SSM Parameter Store** `SecureString` parameters encrypted with the default AWS-managed KMS key (`alias/aws/ssm`). Secrets are seeded out-of-band via `scripts/seed-ssm-secrets.sh` and are **never** stored in Terraform state.

| SSM Parameter Path | Type | Read By | Written By (Runtime) | Description |
| :--- | :--- | :--- | :--- | :--- |
| `/release-radar/<env>/spotify/client_id` | `SecureString` | Ingestion | — (Seed Script) | Spotify App Client ID |
| `/release-radar/<env>/spotify/client_secret` | `SecureString` | Ingestion | — (Seed Script) | Spotify App Client Secret |
| `/release-radar/<env>/spotify/refresh_token` | `SecureString` | Ingestion | Ingestion *(if Spotify rotates token)* | OAuth2 Refresh Token (`user-follow-read`, `user-top-read`) |
| `/release-radar/<env>/discogs/personal_access_token` | `SecureString` | Ingestion | — (Seed Script) | Discogs Personal Access Token |
| `/release-radar/<env>/tmdb/api_read_token` | `SecureString` | API + Ingestion | — (Seed Script) | TMDB v3 Bearer Read Access Token |
| `/release-radar/<env>/igdb/twitch_client_id` | `SecureString` | API + Ingestion | — (Seed Script) | Twitch App Client ID for IGDB v4 |
| `/release-radar/<env>/igdb/twitch_client_secret` | `SecureString` | API + Ingestion | — (Seed Script) | Twitch App Client Secret for IGDB v4 |

*(Note: The MusicBrainz/Discogs `User-Agent` is non-secret and injected via the `HTTP_USER_AGENT` Lambda environment variable. The Twitch/IGDB OAuth access token is cached in DynamoDB under `CACHE#TOKEN#IGDB`, not SSM.)*

**Least-Privilege IAM Separation:**
- **API Lambda Role:** `ssm:GetParameter` / `ssm:GetParameters` restricted strictly to `/release-radar/<env>/tmdb/*` and `/release-radar/<env>/igdb/*` (it never touches Spotify or Discogs secrets); `lambda:InvokeFunction` restricted strictly to the Ingestion Lambda ARN; `dynamodb:GetItem`, `Query`, `PutItem`, `UpdateItem`, `DeleteItem`, `BatchWriteItem` restricted to the table ARN and its `/index/*` ARNs.
- **Ingestion Lambda Role:** `ssm:GetParameter*` on `/release-radar/<env>/*`; `ssm:PutParameter` restricted strictly to `/release-radar/<env>/spotify/refresh_token` (only if Spotify issues a rotated refresh token); DynamoDB item R/W permissions; `sqs:SendMessage` restricted strictly to the Ingestion DLQ ARN.

---

## 2. DynamoDB Single-Table Design

### 2.1 Table Configuration
- **Table Name:** `release-radar-<env>` (e.g., `release-radar-prod`)
- **Billing Mode:** `PAY_PER_REQUEST` (On-Demand)
- **Point-in-Time Recovery (PITR):** `Enabled`
- **Primary Key:**
  - Partition Key: `PK` (`String`)
  - Sort Key: `SK` (`String`)
- **Time-to-Live (TTL):** Enabled on attribute `ttl` (`Number`, Unix epoch seconds — used only for historical sync audit logs and temporary token caches; tracked items and releases never expire automatically unless explicitly configured).

### 2.2 Global Secondary Indexes (GSIs)

| Index Name | Partition Key | Sort Key | Projection | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| **`GSI1`** (`TimelineByDateIndex`) | `GSI1PK` (`S`) | `GSI1SK` (`S`) | `ALL` | Unified chronological feed across **all** categories (`Music`, `TV`, `Games`) sorted by release date. |
| **`GSI2`** (`CategoryTimelineIndex`) | `GSI2PK` (`S`) | `GSI2SK` (`S`) | `ALL` | Category-filtered chronological feed (`Music` only, `TV` only, or `Games` only) sorted by release date. |

> **Why `release_date` lives in `GSI1SK` / `GSI2SK` rather than the Base Table `SK`:**
> Upcoming release dates frequently shift (e.g., a Discogs promo listed simply as `2027` later gains an exact Friday release date `2027-01-15` on Spotify/MusicBrainz, or a TV episode air date moves by a week). Because the base table `SK` uses a date-independent canonical identifier (`RELEASE#<category>#<canonical_id>`), ingestion runs update `release_date`, `GSI1SK`, and `GSI2SK` **in place** via a single `UpdateItem` without creating duplicate rows or losing the user's `is_seen` / `is_dismissed` state.

### 2.3 Entity Key Patterns & Schemas

#### Entity A: Discovered Music Artist (`ARTIST`)
Populated from Spotify (`following` + `top/artists`) and enriched with cached MusicBrainz (`mbid`) and Discogs (`discogs_artist_id`) identifiers so external search-resolution calls happen once per artist rather than on every daily run.

- **`PK`:** `USER#<user_id>`
- **`SK`:** `ARTIST#SPOTIFY#<spotify_artist_id>`
- **`GSI1PK` / `GSI2PK`:** *(Omitted — sparse index exclusion from timeline GSIs)*

```json
{
  "PK": "USER#c4a8f120-9b11-4e2c-8d10-112233445566",
  "SK": "ARTIST#SPOTIFY#2CIMQHirSU0MQqyYHq0eOx",
  "entity_type": "ARTIST",
  "spotify_id": "2CIMQHirSU0MQqyYHq0eOx",
  "artist_name": "deadmau5",
  "normalized_name": "deadmau5",
  "discovery_sources": ["following", "top_medium_term"],
  "genres": ["progressive house", "electro house"],
  "image_url": "https://i.scdn.co/image/...",
  "mbid": "470e4e83-522f-47a2-9c31-937024115727",
  "mbid_status": "RESOLVED",
  "mbid_checked_at": "2026-12-28T06:00:12Z",
  "discogs_artist_id": "109193",
  "discogs_status": "RESOLVED",
  "discogs_checked_at": "2026-12-28T06:00:14Z",
  "is_active": true,
  "last_synced_at": "2026-12-28T06:02:45Z",
  "updated_at": "2026-12-28T06:02:45Z"
}
```
*(Note: `mbid_status` / `discogs_status` can be `"UNCHECKED" | "RESOLVED" | "NOT_FOUND"`. `"NOT_FOUND"` entries are re-probed at most once every 14 days to conserve MusicBrainz/Discogs rate budgets.)*

---

#### Entity B: Tracked TV Show (`TRACKED_TV`)
Created and deleted directly by the user via the in-app **Manage Tracked Shows** screen.

- **`PK`:** `USER#<user_id>`
- **`SK`:** `TRACKED#TV#TMDB#<tmdb_id>`
- **`GSI1PK` / `GSI2PK`:** *(Omitted)*

```json
{
  "PK": "USER#c4a8f120-9b11-4e2c-8d10-112233445566",
  "SK": "TRACKED#TV#TMDB#95396",
  "entity_type": "TRACKED_TV",
  "category": "TV",
  "tmdb_id": 95396,
  "title": "Severance",
  "poster_url": "https://image.tmdb.org/t/p/w500/...",
  "show_status": "Returning Series",
  "first_air_date": "2022-02-17",
  "latest_season_number": 2,
  "added_at": "2026-12-28T10:15:00Z",
  "last_synced_at": "2026-12-28T10:15:02Z"
}
```

---

#### Entity C: Tracked Game (`TRACKED_GAME` — Placeholder-Ready)
Created and deleted directly by the user via the in-app **Manage Tracked Shows & Games** screen.

- **`PK`:** `USER#<user_id>`
- **`SK`:** `TRACKED#GAMES#IGDB#<igdb_id>`
- **`GSI1PK` / `GSI2PK`:** *(Omitted)*

```json
{
  "PK": "USER#c4a8f120-9b11-4e2c-8d10-112233445566",
  "SK": "TRACKED#GAMES#IGDB#26192",
  "entity_type": "TRACKED_GAME",
  "category": "GAMES",
  "igdb_id": 26192,
  "title": "Hollow Knight: Silksong",
  "cover_url": "https://images.igdb.com/igdb/image/upload/t_cover_big/...",
  "platforms": ["PC", "Nintendo Switch", "PS5", "Xbox Series X|S"],
  "release_status": "TBD",
  "added_at": "2026-12-28T10:20:00Z",
  "last_synced_at": "2026-12-28T10:20:01Z"
}
```

---

#### Entity D: Canonical Release Item (`RELEASE`)
Represents a deduplicated Music release (Single, EP, Album), an upcoming/recent TV episode or season premiere, or a Game release.

- **`PK`:** `USER#<user_id>`
- **`SK`:** `RELEASE#<category>#<canonical_id>`
  - **Music `<canonical_id>`:** `M_<16_char_sha256_hex>` derived from `<spotify_artist_id>::<canonical_group_slug>` (see Section 4.3).
  - **TV `<canonical_id>`:** `TMDB_<tmdb_id>_S<zero_padded_season>E<zero_padded_episode>` (e.g., `TMDB_95396_S03E01`), or `TMDB_<tmdb_id>_S<zero_padded_season>_PREMIERE` when TMDB announces a season `air_date` before Episode 1 metadata exists (automatically superseded when `SxxE01` arrives).
  - **Games `<canonical_id>`:** `IGDB_<igdb_id>`
- **`GSI1PK`:** `USER#<user_id>#FEED`
- **`GSI1SK`:** `<sort_date>#<category>#<canonical_id>`
- **`GSI2PK`:** `USER#<user_id>#CAT#<category>` (where `<category>` is `MUSIC`, `TV`, or `GAMES`)
- **`GSI2SK`:** `<sort_date>#<canonical_id>`
  - **`<sort_date>` Normalization Rule:**
    - Full date (`DAY` precision): `YYYY-MM-DD` (e.g., `2027-01-02`)
    - Month-only (`MONTH` precision): `YYYY-MM-01` (with `display_date = "Jan 2027"`)
    - Year-only (`YEAR` precision): `YYYY-12-31` (sorts cleanly after dated items in that year, with `display_date = "2027"`)
    - Unannounced (`TBD` precision): `9999-12-31` (sorts reliably at the end of the `"Later"` bucket, with `display_date = "TBD"`)

```json
{
  "PK": "USER#c4a8f120-9b11-4e2c-8d10-112233445566",
  "SK": "RELEASE#MUSIC#M_8f31c09ab442e71d",
  "GSI1PK": "USER#c4a8f120-9b11-4e2c-8d10-112233445566#FEED",
  "GSI1SK": "2027-01-02#MUSIC#M_8f31c09ab442e71d",
  "GSI2PK": "USER#c4a8f120-9b11-4e2c-8d10-112233445566#CAT#MUSIC",
  "GSI2SK": "2027-01-02#M_8f31c09ab442e71d",
  "entity_type": "RELEASE",
  "release_id": "MUSIC~M_8f31c09ab442e71d",
  "category": "MUSIC",
  "release_subtype": "EP",
  "title": "Subsurface",
  "subtitle": "Overmono",
  "parent_ref": "ARTIST#SPOTIFY#01PnN11ovfen6xUOHfNpn3",
  "release_date": "2027-01-02",
  "sort_date": "2027-01-02",
  "date_precision": "DAY",
  "artwork_url": "https://i.scdn.co/image/...",
  "external_url": "https://open.spotify.com/album/...",
  "sources": ["Spotify", "MusicBrainz", "Discogs"],
  "source_refs": {
    "Spotify": {
      "id": "6QaVfG1pHYl1z15ZxkvVDW",
      "url": "https://open.spotify.com/album/6QaVfG1pHYl1z15ZxkvVDW",
      "raw_title": "Subsurface - EP"
    },
    "MusicBrainz": {
      "id": "b1a9c0e2-77f1-4a33-9a8d-8122f9b10011",
      "url": "https://musicbrainz.org/release-group/b1a9c0e2-77f1-4a33-9a8d-8122f9b10011",
      "raw_title": "Subsurface"
    },
    "Discogs": {
      "id": "3194821",
      "url": "https://www.discogs.com/master/3194821",
      "raw_title": "Subsurface EP"
    }
  },
  "barcode": "5054429182934",
  "is_seen": false,
  "is_dismissed": false,
  "seen_at": null,
  "dismissed_at": null,
  "first_detected_at": "2026-12-20T06:01:10Z",
  "updated_at": "2026-12-28T06:02:11Z"
}
```
*(Note: `release_id` uses `~` instead of `#`, e.g., `MUSIC~M_8f31c09ab442e71d`, so it is 100% URL-path-safe without percent-encoding hazards in API Gateway routes.)*

---

#### Entity E: Sync Lock, Latest Status & Run History (`SYNC_STATUS` / `SYNC_RUN`)
Prevents overlapping scheduled + manual Force Refresh executions and exposes real-time sync progress to the PWA.

- **Latest Status & Distributed Lock:**
  - **`PK`:** `USER#<user_id>`
  - **`SK`:** `SYNC#STATUS`
- **Historical Audit Entry (30-Day TTL):**
  - **`PK`:** `USER#<user_id>`
  - **`SK`:** `SYNC#RUN#<iso_timestamp>#<run_id>` (includes `ttl = now + 2592000`)
- **Provider Token Cache (e.g., Twitch/IGDB 60-day OAuth Bearer Token):**
  - **`PK`:** `USER#<user_id>`
  - **`SK`:** `CACHE#TOKEN#IGDB` (encrypted at rest via DynamoDB SSE, `ttl = expires_at - 300`)

```json
{
  "PK": "USER#c4a8f120-9b11-4e2c-8d10-112233445566",
  "SK": "SYNC#STATUS",
  "entity_type": "SYNC_STATUS",
  "status": "COMPLETED",
  "active_run_id": "run_20261228T060000Z_a91c",
  "trigger": "SCHEDULED",
  "lock_expires_at": 1798438500,
  "started_at": "2026-12-28T06:00:01Z",
  "completed_at": "2026-12-28T06:03:18Z",
  "stats": {
    "spotify_artists_total": 142,
    "artists_scanned_this_run": 142,
    "music_releases_upserted": 19,
    "tv_shows_checked": 14,
    "tv_releases_upserted": 6,
    "games_checked": 5,
    "games_releases_upserted": 5,
    "provider_warnings": []
  }
}
```

---

### 2.4 Complete Access Pattern Matrix (Zero Table Scans)

| Access Pattern | Target | Operation & Key Condition |
| :--- | :--- | :--- |
| **1. Get unified feed (All categories, >= 14 days ago)** | `GSI1` | `Query`: `GSI1PK = "USER#<uid>#FEED"` AND `GSI1SK >= "<today - 14d>"` |
| **2. Get category-filtered feed (`MUSIC`, `TV`, or `GAMES`)** | `GSI2` | `Query`: `GSI2PK = "USER#<uid>#CAT#<cat>"` AND `GSI2SK >= "<today - 14d>"` |
| **3. Mark release as Seen or Dismissed** | Base Table | `UpdateItem`: `PK = "USER#<uid>"`, `SK = "RELEASE#<cat>#<id>"` (`SET is_seen = :s, is_dismissed = :d`) |
| **4. Idempotent release upsert during ingestion** | Base Table | `UpdateItem`: `PK = "USER#<uid>"`, `SK = "RELEASE#<cat>#<id>"` (`is_seen = if_not_exists(is_seen, :false)`) |
| **5. List all discovered Spotify artists (with cached MBID/Discogs IDs)** | Base Table | `Query`: `PK = "USER#<uid>"` AND `SK begins_with "ARTIST#SPOTIFY#"` |
| **6. List all tracked TV shows** | Base Table | `Query`: `PK = "USER#<uid>"` AND `SK begins_with "TRACKED#TV#"` |
| **7. List all tracked Games** | Base Table | `Query`: `PK = "USER#<uid>"` AND `SK begins_with "TRACKED#GAMES#"` |
| **8. Remove tracked TV show / Game + purge its releases** | Base Table | `DeleteItem` on `TRACKED#...` + `Query` (`SK begins_with "RELEASE#TV#TMDB_<id>"`) -> `BatchWriteItem` deletes |
| **9. Acquire sync lock (prevent concurrent Force Refresh)** | Base Table | `UpdateItem` on `SK = "SYNC#STATUS"` with `ConditionExpression: attribute_not_exists(#s) OR #s <> :running OR lock_expires_at < :now` |
| **10. Poll current sync status** | Base Table | `GetItem`: `PK = "USER#<uid>"`, `SK = "SYNC#STATUS"` |

---

### 2.5 Chronological Timeline Bucketing Rules

Given the client's local calendar date `today` (computed using the `tz` query parameter, defaulting to `Europe/London` / `UTC`):

| Timeline Section | Mathematical Date Condition (`sort_date` / `date_precision`) | Sort Order Within Section |
| :--- | :--- | :--- |
| **1. This Week** | `today <= sort_date <= today + 7 days` (and `date_precision == "DAY"`) | Ascending (`today` first, annotated with an **`Out Today`** badge, through `+7d`) |
| **2. Next 30 Days** | `today + 7 days < sort_date <= today + 30 days` | Ascending (soonest upcoming drops first) |
| **3. Recently Dropped (Last 14 Days)** | `today - 14 days <= sort_date < today` | **Descending** (most recent drops first, e.g., yesterday's Friday drop at the top) |
| **4. Later** | `sort_date > today + 30 days` OR `date_precision in ("YEAR", "TBD")` | Ascending (`9999-12-31` `TBD` items naturally appear last) |

---

## 3. HTTP API Route Contract

- **Base URL:** `https://<api-id>.execute-api.<region>.amazonaws.com/v1`
- **Authentication:** Every route requires `Authorization: Bearer <cognito_jwt>`.
- **Content-Type:** `application/json; charset=utf-8`
- **Standard Error Envelope (`4xx` / `5xx`):**
  ```json
  {
    "error": {
      "code": "SYNC_ALREADY_RUNNING",
      "message": "An ingestion run is already in progress.",
      "request_id": "d8f29c11-4a2b-4f8c-9e01-998877665544"
    }
  }
  ```

### 3.1 Endpoint Summary

| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/v1/releases` | Fetch grouped release timeline (`this_week`, `next_30_days`, `recently_dropped`, `later`). |
| `PATCH` | `/v1/releases/{release_id}` | Toggle `is_seen` and/or `is_dismissed` on a release card. |
| `GET` | `/v1/search/tv` | Search TV shows via TMDB API (`?q=<query>`) with `is_tracked` annotation. |
| `GET` | `/v1/tracked/tv` | List all currently tracked TV shows from DynamoDB. |
| `POST` | `/v1/tracked/tv` | Track a TV show (`{ "tmdb_id": 95396 }`) and immediately hydrate upcoming air dates. |
| `DELETE` | `/v1/tracked/tv/{tmdb_id}` | Untrack a TV show and remove its associated timeline releases. |
| `GET` | `/v1/search/games` | Search games via IGDB API (`?q=<query>`) with `is_tracked` annotation (graceful fallback if unconfigured). |
| `GET` | `/v1/tracked/games` | List all currently tracked games from DynamoDB. |
| `POST` | `/v1/tracked/games` | Track a game (`{ "igdb_id": 26192 }`) and immediately hydrate release dates. |
| `DELETE` | `/v1/tracked/games/{igdb_id}` | Untrack a game and remove its associated timeline releases. |
| `GET` | `/v1/artists` | List Spotify-discovered artists and cross-provider (`MusicBrainz`, `Discogs`) resolution status. |
| `POST` | `/v1/sync` | Trigger an asynchronous **Force Refresh** ingestion run (`202 Accepted`). |
| `GET` | `/v1/sync/status` | Get current/last ingestion status, lock state, and summary statistics. |

---

### 3.2 Detailed Endpoint Payloads

#### `GET /v1/releases`
- **Query Parameters:**
  - `category` *(optional)*: `ALL` *(default)* | `MUSIC` | `TV` | `GAMES`
  - `include_dismissed` *(optional)*: `false` *(default)* | `true`
  - `tz` *(optional)*: IANA timezone name, default `Europe/London`
- **Response (`200 OK`):**
  ```json
  {
    "generated_at": "2026-12-28T11:40:00Z",
    "timezone": "Europe/London",
    "last_synced_at": "2026-12-28T06:03:18Z",
    "counts": {
      "total": 28,
      "this_week": 5,
      "next_30_days": 9,
      "recently_dropped": 8,
      "later": 6
    },
    "sections": {
      "this_week": [
        {
          "release_id": "MUSIC~M_8f31c09ab442e71d",
          "category": "MUSIC",
          "release_subtype": "EP",
          "title": "Subsurface",
          "subtitle": "Overmono",
          "release_date": "2027-01-01",
          "date_precision": "DAY",
          "is_out_today": false,
          "artwork_url": "https://i.scdn.co/image/...",
          "external_url": "https://open.spotify.com/album/...",
          "sources": ["Spotify", "MusicBrainz", "Discogs"],
          "source_links": {
            "Spotify": "https://open.spotify.com/album/...",
            "MusicBrainz": "https://musicbrainz.org/release-group/...",
            "Discogs": "https://www.discogs.com/master/..."
          },
          "is_seen": false,
          "is_dismissed": false
        }
      ],
      "next_30_days": [],
      "recently_dropped": [],
      "later": []
    }
  }
  ```

#### `PATCH /v1/releases/{release_id}`
- **Path Parameter:** `release_id` (e.g., `MUSIC~M_8f31c09ab442e71d` or `TV~TMDB_95396_S02E04`)
- **Request Body:**
  ```json
  {
    "is_seen": true,
    "is_dismissed": false
  }
  ```
  *(Either field or both may be provided.)*
- **Response (`200 OK`):** Updated release object (`release_id`, `is_seen`, `seen_at`, `is_dismissed`, `dismissed_at`).

#### `GET /v1/search/tv?q={query}` & `POST /v1/tracked/tv` & `DELETE /v1/tracked/tv/{tmdb_id}`
- **`GET /v1/search/tv?q=severance` (`200 OK`):**
  ```json
  {
    "results": [
      {
        "tmdb_id": 95396,
        "title": "Severance",
        "first_air_date": "2022-02-17",
        "overview": "Mark leads a team of office workers whose memories have been surgically divided...",
        "poster_url": "https://image.tmdb.org/t/p/w342/...",
        "is_tracked": true
      }
    ]
  }
  ```
- **`POST /v1/tracked/tv` Request:** `{ "tmdb_id": 95396 }`
  - Fetches `/3/tv/95396` from TMDB, writes `TRACKED#TV#TMDB#95396`, and immediately extracts `next_episode_to_air`, `last_episode_to_air` (if within 14 days), and any upcoming season premiere date into `RELEASE#TV#*` items so the show appears on the user's timeline immediately.
  - **Response (`201 Created`):** `{ "tracked": { ... }, "releases_hydrated": 1 }`
- **`DELETE /v1/tracked/tv/95396` (`200 OK`):** `{ "deleted": true, "tmdb_id": 95396, "releases_purged": 2 }`

#### `GET /v1/search/games?q={query}` & `POST /v1/tracked/games` & `DELETE /v1/tracked/games/{igdb_id}`
- Mirrors the TV tracking contract (`igdb_id`, `title`, `cover_url`, `platforms`, `first_release_date`, `is_tracked`).
- **Placeholder-Ready Behaviour:** If IGDB SSM credentials (`/release-radar/<env>/igdb/*`) are still set to placeholder values (`"UNCONFIGURED"`), `GET /v1/search/games` returns `200 OK` with `{ "provider_configured": false, "results": [] }` so the UI can display a clean setup hint while still allowing manual/existing tracked game management. Also supports manual placeholder game tracking (`POST /v1/tracked/games` with `{ "igdb_id": 26192 }` when configured, or `{ "custom_title": "...", "release_date": "2027-03-15" }` if desired).

#### `POST /v1/sync` (Manual Force Refresh) & `GET /v1/sync/status`
- **`POST /v1/sync`:**
  - Acquires/checks the `SYNC#STATUS` lock in DynamoDB (`lock_expires_at = now + 900s`).
  - If a sync is already actively running, returns `409 Conflict` (`SYNC_ALREADY_RUNNING`) with the active `run_id`.
  - Otherwise invokes the Ingestion Lambda asynchronously (`InvocationType="Event"`) and immediately returns **`202 Accepted`**:
    ```json
    {
      "run_id": "run_20261228T114200Z_f402",
      "status": "RUNNING",
      "started_at": "2026-12-28T11:42:00Z"
    }
    ```
- **`GET /v1/sync/status`:** Returns the `SYNC#STATUS` item (`status`, `started_at`, `completed_at`, `stats`).

---

## 4. Extensible Provider Interface, Rate-Limiting & Deduplication Strategy

### 4.1 Pluggable Music Provider Interface
All music release sources implement a uniform Python `Protocol` in `backend/src/release_radar/providers/base.py`. Adding **Bandcamp RSS**, **Beatport**, or **SoundCloud** later requires zero modifications to the DynamoDB schema or deduplication engine—only registering a new provider instance.

```python
from dataclasses import dataclass
from datetime import date
from typing import Protocol, Literal

ReleaseSubtype = Literal["ALBUM", "EP", "SINGLE"]
DatePrecision = Literal["DAY", "MONTH", "YEAR", "TBD"]

@dataclass(frozen=True)
class ArtistContext:
    spotify_id: str
    name: str
    normalized_name: str
    genres: list[str]
    provider_ids: dict[str, str]  # e.g. {"Spotify": "...", "MusicBrainz": "...", "Discogs": "..."}

@dataclass(frozen=True)
class RawMusicRelease:
    source_name: str              # e.g. "Spotify", "MusicBrainz", "Discogs", "Bandcamp"
    source_release_id: str
    parent_spotify_artist_id: str
    artist_display_name: str
    raw_title: str
    release_subtype: ReleaseSubtype
    release_date: str             # ISO YYYY-MM-DD, YYYY-MM, YYYY, or "TBD"
    date_precision: DatePrecision
    external_url: str
    artwork_url: str | None = None
    barcode: str | None = None    # UPC / EAN when available

class MusicReleaseProvider(Protocol):
    source_name: str

    def resolve_artist_id(self, artist: ArtistContext) -> str | None:
        """Resolve and return the provider-specific artist ID (cached on the ARTIST DynamoDB item)."""
        ...

    def fetch_recent_and_upcoming(
        self,
        artist: ArtistContext,
        provider_artist_id: str,
        lookback_floor: date,
    ) -> list[RawMusicRelease]:
        """Return releases with release_date >= lookback_floor (today - 14 days) or upcoming."""
        ...
```

---

### 4.2 External API Rate-Limiting, User-Agent & Execution Budget Strategy

| Provider | Official Rate Limit | Required Headers | Release Radar Enforcement Mechanism |
| :--- | :--- | :--- | :--- |
| **Spotify Web API** | Rolling ~30s window (~180+ req/min typical) | `Authorization: Bearer <access_token>` | Token refreshed once per Lambda run via `refresh_token`. Discovers artists via paginated `GET /v1/me/following?type=artist&limit=50` + `GET /v1/me/top/artists?time_range=short_term` & `medium_term`. Queries `GET /v1/artists/{id}/albums?include_groups=album,single&limit=20`. Honors HTTP `429` `Retry-After` + jitter. |
| **MusicBrainz API** | **Strict 1 req / sec** per IP / `User-Agent` (503 + IP block if violated) | `User-Agent: ReleaseRadar/1.0.0 ( <contact> )` | Single-threaded **monotonic token-bucket limiter (`min_interval = 1.10s`)**—never parallelized. Artist `mbid` is resolved once and cached in DynamoDB (`ARTIST` item). Subsequent runs make just **1 call per artist**: `GET /ws/2/artist/{mbid}?inc=release-groups&fmt=json`. |
| **Discogs API** | **60 req / min** (Authenticated with PAT) | `Authorization: Discogs token=<PAT>` + unique `User-Agent` | Monotonic limiter (`min_interval = 1.05s`) **plus** adaptive header inspection of `X-Discogs-Ratelimit-Remaining` (automatically slows to `2.0s` when remaining `< 8`). Cached `discogs_artist_id` in DynamoDB avoids daily search queries; polls `GET /artists/{id}/releases?sort=year&sort_order=desc&per_page=25`. |
| **TMDB API v3** | ~40–50 req / sec | `Authorization: Bearer <read_token>` | Lightweight `10 req/sec` throttle. One `GET /3/tv/{series_id}` call per tracked show returns `next_episode_to_air`, `last_episode_to_air`, and full `seasons[]` list in a single payload. |
| **IGDB API v4** | **4 req / sec** | `Client-ID` + `Authorization: Bearer <twitch_token>` | `4 req/sec` limiter. Batches up to 50 tracked `igdb_id`s into **1 single Apicalypse query** (`POST /v4/games` with `fields name,cover.image_id,platforms.abbreviation,release_dates.*; where id = (...);`). |

#### Cross-Provider Artist Resolution & Homonym Guardrail
Underground electronic aliases (e.g., short names like *"Bicep"*, *"Logic"*, *"Disclosure"*, *"Joy Orbison"*) frequently have homonyms on MusicBrainz and Discogs:
1. When resolving an uncached Spotify artist on MusicBrainz or Discogs, the resolver scores candidate hits using exact normalized name match (`+50`), electronic/dance genre/disambiguation tag affinity (`+25`), and cross-checking 1–2 known Spotify album titles against the candidate's release list (`+40`) when multiple exact-name artists exist.
2. Once resolved (or marked `NOT_FOUND`), the mapping is persisted on `ARTIST#SPOTIFY#<id>`, cutting steady-state MusicBrainz and Discogs request counts by **>50%**.

#### Lambda 15-Minute Timeout Budget & Staleness Rotation
- Ingestion Lambda is configured with `timeout = 900` seconds (15 minutes) and `memory_size = 256` MB (`arm64`).
- **Concurrency Across Providers, Serialized Within Each Provider:** Because Spotify, MusicBrainz (`1.1s/req`), and Discogs (`1.05s/req`) have *independent* rate-limit buckets, the orchestrator uses a 3-worker provider pool (one dedicated rate-limited worker per music provider). Scanning **200 followed artists** across all three providers concurrently takes **~220 seconds (~3.7 minutes)**—well below the 900-second ceiling.
- **Large-Library Safety Cap (> 500 Artists):** Artists are sorted by `last_synced_at ASC NULLS FIRST` (with `top_short_term` artists boosted). Each run enforces a `soft_deadline = context.get_remaining_time_in_millis() - 60_000`; if a user follows 1,000+ artists, the orchestrator cleanly checkpoints after ~600 artists, proceeds to TV/Games sync, records `artists_scanned_this_run` in `SYNC#STATUS`, and automatically finishes the oldest remaining artists on the next run—preventing hard Lambda timeouts.
- **Failure Isolation & SQS DLQ:** Transient single-artist 5xx errors are logged in `provider_warnings` without aborting the entire sync. Unhandled crashes or EventBridge delivery failures route automatically to the **Amazon SQS Dead-Letter Queue (`release-radar-ingestion-dlq`)**, triggering a CloudWatch Alarm.

---

### 4.3 Multi-Source Music Deduplication Strategy

Electronic singles and EPs regularly exhibit slight naming and date discrepancies across Spotify, MusicBrainz, and Discogs (for example, `"Glue - Single"` on Spotify vs. `"Glue EP"` on Discogs vs. `"Glue"` release-group on MusicBrainz, or a Discogs vinyl white-label dated two weeks before the Friday digital release).

Release Radar merges releases per artist using a deterministic **3-Stage Pipeline**:

```mermaid
flowchart LR
    Raw["Raw Provider Releases\n(Spotify, MusicBrainz, Discogs)"] --> Norm["Stage 1:\nText & Edition Normalization"]
    Norm --> Cluster["Stage 2:\nArtist-Scoped Clustering\n(Barcode OR Fuzzy Title + Date Window)"]
    Cluster --> Merge["Stage 3:\nAttribute Precedence &\nSource Badge Aggregation"]
    Merge --> Upsert["Idempotent DynamoDB UpdateItem\n(Preserves is_seen / is_dismissed)"]
```

#### Stage 1: Artist & Title Canonical Normalization
1. **Unicode & Case:** NFKD normalization, strip combining diacritics (`"Åme"` -> `"ame"`, `"Röyksopp"` -> `"royksopp"`), lowercase.
2. **Artist Anchor:** Because every music provider query is initiated from a known `ARTIST#SPOTIFY#<spotify_id>`, **all candidate releases for that artist already share the exact `parent_spotify_artist_id`** (Discogs numeric suffixes like `"Bicep (2)"` are stripped during resolution).
3. **Title Stripping (Base Title Slug):**
   - Remove featuring clauses in title (`(feat. ...)`, `[ft. ...]`).
   - Strip trailing format/edition noise suffixes while keeping distinct remix packages separate:
     - Stripped: `"- single"`, `"- ep"`, `"(ep)"`, `"[ep]"`, `"(original mix)"`, `"(album version)"`, `"(deluxe edition)"`, `"(remastered ...)"`.
     - **Preserved** as distinct tokens: `"remix"`, `"remixes"`, `"vip"`, `"dub"`, `"live"`, `"instrumentals"` (so `"Subsurface EP"` and `"Subsurface (Remixes)"` remain two separate release cards rather than falsely collapsing!).
   - Collapse all non-alphanumeric punctuation into single spaces and trim -> `normalized_base_title`.

#### Stage 2: Clustering & Equivalence Rules (Within Same `parent_spotify_artist_id`)
Two `RawMusicRelease` records `A` and `B` for the same `parent_spotify_artist_id` merge into the same cluster if **any** of the following hold:
1. **Exact Barcode / UPC Match:** `A.barcode` and `B.barcode` are both non-empty and identical.
2. **Exact Normalized Base Title + Compatible Release Window:**
   - `A.normalized_base_title == B.normalized_base_title`, **AND**:
     - Both have `DAY` precision and `|A.date - B.date| <= 28 days` (handles vinyl promo vs. Friday streaming street-date offsets), **OR**
     - At least one source has `MONTH` or `YEAR` precision (common on Discogs) and shares the same `YYYY` (or adjacent Dec/Jan boundary within 31 days).
3. **High-Similarity Fuzzy Title Match (`Jaro-Winkler >= 0.92` or Token-Set exact subset) + Tight Date Window (`<= 14 days`):**
   - Catches minor punctuation/sub-track variations (e.g., `"Do You Feel My Love"` vs `"Do U Feel My Love"`) dropping within the same two-week release cycle, while preventing a 2018 self-titled album and a 2027 self-titled single from colliding.

#### Stage 3: Canonical ID, Attribute Precedence & Source Badge Union
For each merged cluster:
- **Deterministic Canonical ID (`<canonical_id>`):**
  - Computed as `M_` + first 16 hex chars of `SHA256(f"{parent_spotify_artist_id}::{canonical_base_title}::{release_epoch_bucket}")`, where `release_epoch_bucket` is the release year (`YYYY`) so a true re-titled/same-named release many years apart stays distinct, while intra-year date refinements (`YEAR` -> `DAY`) hash to the **exact same `SK`**!
  - *(Edge case Dec/Jan shift:* Before writing a new `RELEASE#MUSIC#*` item in Dec/Jan, the deduplicator checks existing releases for that artist within `±28 days`; if a match already exists in DynamoDB, it reuses that existing item's `canonical_id` so the `SK` never forks.)*
- **`sources` Badge Array:** Union of contributing providers ordered canonically: `["Spotify", "MusicBrainz", "Discogs"]` (plus future providers like `"Bandcamp"`).
- **Field Precedence Rules:**
  - `release_date` & `date_precision`: Highest precision wins (`DAY` > `MONTH` > `YEAR` > `TBD`). When multiple providers supply `DAY` precision, prefer `Spotify` > `MusicBrainz` > `Discogs` (as Spotify reflects the exact streaming availability date).
  - `title`: Cleanest display title (prefer `MusicBrainz` or stripped `Spotify` title without `" - Single"` suffix).
  - `artwork_url`: `Spotify` (640px CDN) > `Discogs` (`cover_image`) > `MusicBrainz` (Cover Art Archive front-500) > UI fallback artwork.
  - `external_url`: `Spotify` > `Bandcamp` (future) > `Discogs` > `MusicBrainz` (while `source_refs` retains clickable URLs for every individual badge!).
  - `release_subtype`: `"EP"` if any source explicitly classifies it as `EP` (Spotify groups 4–6 track EPs under `"single"`, whereas MusicBrainz `secondary-types: ["EP"]` and Discogs format `"EP"` identify EPs accurately!); otherwise `"ALBUM"` or `"SINGLE"`.

#### Idempotent DynamoDB Upsert Expression
Every release write uses `UpdateItem` so user state (`is_seen`, `is_dismissed`, `first_detected_at`) is **strictly preserved** across daily syncs and manual Force Refreshes:

```text
UPDATE release-radar-prod
KEY: PK = "USER#<uid>", SK = "RELEASE#MUSIC#<canonical_id>"
SET
  GSI1PK = :gsi1pk,
  GSI1SK = :gsi1sk,
  GSI2PK = :gsi2pk,
  GSI2SK = :gsi2sk,
  entity_type = :etype,
  release_id = :rid,
  category = :cat,
  release_subtype = :subtype,
  title = :title,
  subtitle = :subtitle,
  parent_ref = :pref,
  release_date = :rdate,
  sort_date = :sdate,
  date_precision = :dprec,
  artwork_url = :art,
  external_url = :url,
  sources = :sources,
  source_refs = :srefs,
  updated_at = :now,
  first_detected_at = if_not_exists(first_detected_at, :now),
  is_seen = if_not_exists(is_seen, :false),
  is_dismissed = if_not_exists(is_dismissed, :false)
```
