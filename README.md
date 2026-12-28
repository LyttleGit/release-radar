# Release Radar

**Release Radar** is a personal, serverless, mobile-first Progressive Web App (PWA) hosted on AWS and provisioned 100% with Terraform. It aggregates upcoming and recently dropped **Music**, **TV Shows**, and **Games** into a single deduplicated chronological timeline—purpose-built to catch underground electronic Friday music drops alongside self-managed TV episode/season premieres and game launches.

> **Architectural Deep Dive:** See [`docs/architecture.md`](./docs/architecture.md) for the exact DynamoDB single-table key design (`PK`/`SK` + GSIs), HTTP API route contract, and external API rate-limiting and multi-source deduplication specification.

---

## Key Capabilities

- **Unified Mobile-First Timeline:** Chronological feed grouped into **This Week**, **Next 30 Days**, **Recently Dropped (Last 14 Days)**, and **Later**, with instant filter chips for **Music**, **TV**, and **Games**, plus per-item **Mark as Seen** and **Dismiss** toggles.
- **Spotify Artist Discovery + Multi-Source Music Detection:** Discovers your favourite artists exclusively from Spotify (`following` + `top/artists`) and scans **Spotify**, **MusicBrainz**, and **Discogs** via a pluggable provider interface (ready for Bandcamp RSS and additional sources). Identical releases across providers merge into one canonical card displaying source detection badges (`Spotify`, `MusicBrainz`, `Discogs`).
- **Self-Managed TV Tracking (TMDB):** Built-in **Manage Tracked Shows** search and tracking UI powered directly by the TMDB API (no Trakt or third-party tracker dependencies), polling `next_episode_to_air` and upcoming season air dates daily.
- **Placeholder-Ready Games Tracking (IGDB):** Full DynamoDB schema, `Games` filter chip, and in-app search/track management backed by IGDB (via Twitch OAuth2 Client Credentials).
- **Enterprise-Grade AWS Security & Near-Zero Cost:** Locked-down single-user **Amazon Cognito** authentication, private **S3 + CloudFront (OAC)** hosting, **AWS SSM Parameter Store (`SecureString`)** for £0 secret storage, **SQS Dead-Letter Queue (DLQ)** failure capture, and **GitHub Actions OIDC** + **AWS IAM Identity Center (SSO)** with **zero IAM users or static access keys**.

---

## System Architecture

### Mermaid Architecture Diagram

```mermaid
flowchart TB
    subgraph Client["Mobile / Desktop Browser (PWA)"]
        PWA["React + Vite + TypeScript\nMobile-First UI"]
    end

    subgraph Edge["AWS Frontend Hosting"]
        CF["Amazon CloudFront\n(HTTPS + OAC)"]
        S3Web["Amazon S3 Bucket\n(Private Static Assets)"]
        CF -->|"SigV4 via OAC"| S3Web
    end

    subgraph Auth["Authentication"]
        Cognito["Amazon Cognito User Pool\n(Single-User, Self-Signup Disabled)"]
    end

    subgraph APILayer["Serverless API Layer"]
        APIGW["Amazon API Gateway\n(HTTP API v2 + JWT Authorizer)"]
        APILambda["API Lambda\n(Python 3.12 / arm64)"]
        APIGW -->|"Invoke"| APILambda
    end

    subgraph Ingestion["Scheduled & On-Demand Ingestion"]
        Scheduler["Amazon EventBridge Scheduler\n(Daily Cron, e.g. 06:00 UTC)"]
        IngestLambda["Ingestion Lambda\n(Python 3.12 / arm64)"]
        DLQ["Amazon SQS\nDead-Letter Queue (DLQ)"]
        Scheduler -->|"Daily Trigger"| IngestLambda
        Scheduler -.->|"Delivery Failure"| DLQ
        IngestLambda -.->|"Async OnFailure"| DLQ
    end

    subgraph State["Persistence & Secrets"]
        DDB[("Amazon DynamoDB\nSingle Table (On-Demand + PITR)\nPK / SK + GSI1 + GSI2")]
        SSM["AWS SSM Parameter Store\n(Standard SecureString via aws/ssm KMS)"]
    end

    subgraph External["External Media APIs"]
        Spotify["Spotify Web API\n(OAuth2 Refresh Token)"]
        MB["MusicBrainz API\n(1 req/s + Custom User-Agent)"]
        Discogs["Discogs API\n(PAT, 60 req/min + User-Agent)"]
        TMDB["TMDB API v3\n(TV Search & Air Dates)"]
        IGDB["IGDB / Twitch API\n(Games Search & Releases)"]
    end

    subgraph CICD["Zero-Static-Key CI/CD & Ops"]
        GHA["GitHub Actions\n(OIDC Federation)"]
        SSO["AWS IAM Identity Center\n(Local CLI / Terraform Ops)"]
    end

    PWA -->|"1. Load Static PWA"| CF
    PWA -->|"2. SRP Auth -> JWT"| Cognito
    PWA -->|"3. Bearer JWT Requests"| APIGW
    APIGW -.->|"Validate JWT"| Cognito

    APILambda -->|"Query / Upsert / Toggle"| DDB
    APILambda -->|"Read TMDB / IGDB Tokens"| SSM
    APILambda -->|"In-App Search Proxy"| TMDB
    APILambda -->|"In-App Search Proxy"| IGDB
    APILambda -->|"Async Invoke (Force Refresh)"| IngestLambda

    IngestLambda -->|"Read / Rotate API Secrets"| SSM
    IngestLambda -->|"Batch Read & Idempotent Upsert"| DDB
    IngestLambda -->|"Artists + Albums/Singles"| Spotify
    IngestLambda -->|"MBID + Release-Groups"| MB
    IngestLambda -->|"Artist ID + Releases"| Discogs
    IngestLambda -->|"next_episode_to_air / Seasons"| TMDB
    IngestLambda -->|"Tracked Game Dates"| IGDB

    GHA -->|"AssumeRoleWithWebIdentity"| Edge
    GHA -->|"Terraform Apply"| APILayer
    GHA -->|"Terraform Apply"| Ingestion
    SSO -->|"Short-Lived Session"| State
```

### ASCII Overview

```text
+-----------------------------------------------------------------------------+
|                        Mobile / Desktop PWA Client                          |
|                   (React + Vite + TypeScript + Tailwind)                    |
+-------------------+--------------------+--------------------+---------------+
                    |                    |                    |
     1. Static Assets (HTTPS)   2. SRP Login (JWT)   3. API Calls (Bearer JWT)
                    v                    v                    v
          +-------------------+  +---------------+  +-------------------------+
          | Amazon CloudFront |  | Amazon Cognito|<-| API Gateway (HTTP API)  |
          |   + OAC (SigV4)   |  |  User Pool    |  | (Cognito JWT Authorizer)|
          +---------+---------+  | (1 User Only) |  +------------+------------+
                    |            +---------------+               |
                    v                                            v
          +-------------------+                        +-------------------+
          | Private S3 Bucket |                        |    API Lambda     |
          |  (Frontend Build) |                        |   (Python 3.12)   |
          +-------------------+                        +---+-----+-----+---+
                                                           |     |     |
         +-------------------------------------------------+     |     |
         | Async Invoke ("Force Refresh" POST /v1/sync)          |     |
         v                                                       |     |
+--------------------+     +-----------------------+             |     |
| EventBridge        |---->|   Ingestion Lambda    |             |     |
| Scheduler (Daily)  |     |     (Python 3.12)     |             |     |
+---------+----------+     +---+-------+-------+---+             |     |
          |                    |       |       |                 |     |
          | Failure            |Fail   |       |                 |     |
          v                    v       |       |                 |     |
    +--------------------------+       |       |                 |     |
    |  Amazon SQS DLQ (Failed  |       |       |                 |     |
    |   Ingestion Payloads)    |       |       |                 |     |
    +--------------------------+       |       |                 |     |
                                       |       v                 v     |
                                       |  +-------------------------+  |
                                       |  |   Amazon DynamoDB       |  |
                                       |  | Single-Table Design     |  |
                                       |  | On-Demand + PITR + GSIs |  |
                                       |  +-------------------------+  |
                                       |                               |
                                       v                               v
                             +-------------------------------------------+
                             |   AWS SSM Parameter Store (SecureString)  |
                             |  Spotify | Discogs | TMDB | IGDB Secrets  |
                             +---------------------+---------------------+
                                                   |
           +-----------------+-----------------+---+-------------+---------------+
           v                 v                 v                 v               v
     +-----------+    +--------------+   +-----------+     +-----------+   +-----------+
     |  Spotify  |    | MusicBrainz  |   |  Discogs  |     |   TMDB    |   |   IGDB    |
     |  Web API  |    |  API (1 r/s) |   | (60 r/m)  |     |  API v3   |   | (Twitch)  |
     +-----------+    +--------------+   +-----------+     +-----------+   +-----------+
```

---

## Component Responsibilities

| Component | AWS / Tech Stack | Responsibility |
| :--- | :--- | :--- |
| **PWA Frontend** | React, Vite, TypeScript, Tailwind CSS, `vite-plugin-pwa` | Mobile-first timeline grouped into 4 date buckets, category filter chips (`Music`, `TV`, `Games`), source badges, optimistic Seen/Dismiss toggles, in-app **Manage Tracked Shows & Games** search view, and manual **Force Refresh** trigger. |
| **Static Hosting & CDN** | Amazon S3 + Amazon CloudFront (OAC) | Serves static PWA assets globally over HTTPS. S3 blocks 100% of public access; CloudFront signs origin requests using Origin Access Control (OAC) and enforces SPA routing + security headers. |
| **Authentication** | Amazon Cognito User Pool | Single-user authentication (`allow_admin_create_user_only = true`, self-sign-up disabled). Issues OIDC/JWT tokens validated natively at the API Gateway edge before any Lambda invocation occurs. |
| **HTTP API Layer** | Amazon API Gateway (HTTP API v2) + API Lambda (Python 3.12) | Exposes RESTful JSON endpoints for reading the release timeline, toggling seen/dismissed states, proxying TMDB/IGDB search queries (keeping API tokens server-side), managing tracked TV/Games, and triggering async refreshes. |
| **Ingestion Engine** | Amazon EventBridge Scheduler + Ingestion Lambda (Python 3.12) | Runs daily (and on manual Force Refresh). Syncs followed/top artists from Spotify, resolves and caches MusicBrainz MBIDs and Discogs Artist IDs, fetches releases through a modular provider interface, deduplicates multi-source music drops, and refreshes TMDB episode/season dates and IGDB game dates. |
| **Failure Recovery** | Amazon SQS Dead-Letter Queue (DLQ) + CloudWatch Alarms | Captures failed EventBridge Scheduler deliveries and asynchronous Ingestion Lambda invocations (`on_failure` destination) with full event context for diagnostics and redrive. |
| **Database** | Amazon DynamoDB (On-Demand, PITR) | Single-table store holding discovered artists (with cached cross-provider IDs), tracked TV shows, tracked games, canonical deduplicated release items, user seen/dismissed states, and ingestion lock/run status. |
| **Secrets Store** | AWS SSM Parameter Store (`SecureString`) | Stores API credentials (`Spotify`, `Discogs`, `TMDB`, `IGDB`) encrypted via the default `alias/aws/ssm` KMS key at **£0.00/month** (avoiding Secrets Manager per-secret fixed fees). |
| **Infrastructure as Code** | Terraform (`>= 1.10`) + S3 Remote Backend | Declaratively provisions every AWS resource with modular boundaries, native S3 state locking (`use_lockfile = true`), and strict per-Lambda least-privilege IAM policies. |
| **CI/CD & Operations** | GitHub Actions OIDC + IAM Identity Center (SSO) | Passwordless, key-free deployments using short-lived STS tokens via `token.actions.githubusercontent.com` in CI and AWS SSO profiles locally. |

---

## Monorepo Folder Structure

```text
release-radar/
├── .github/
│   └── workflows/
│       ├── ci.yml                      # PR checks: ruff, mypy, pytest, vitest, tsc, terraform fmt/validate/plan
│       └── deploy.yml                  # Main branch deploy via GitHub OIDC: Terraform apply, S3 sync, CF invalidation
├── docs/
│   └── architecture.md                 # DynamoDB single-table schema, API contract, rate-limiting & dedup spec
├── frontend/
│   ├── public/                         # PWA icons, manifest assets, apple-touch-icon
│   ├── src/
│   │   ├── api/                        # Typed API client with Cognito Bearer token injection
│   │   ├── auth/                       # Cognito SRP login screen, token refresh & session context
│   │   ├── components/
│   │   │   ├── feed/                   # TimelineSection, ReleaseCard, SourceBadges, FilterChips, SeenDismissButton
│   │   │   ├── manage/                 # TrackedMediaDrawer, TmdbSearchBox, IgdbSearchBox, TrackedList
│   │   │   └── layout/                 # MobileHeader, SyncStatusBanner, BottomNav
│   │   ├── hooks/                      # useReleases, useTrackedMedia, useSyncStatus
│   │   ├── types/                      # Shared TypeScript interfaces matching API contract
│   │   ├── utils/                      # Date bucketing helpers & timezone formatting
│   │   ├── App.tsx
│   │   └── main.tsx
│   ├── index.html
│   ├── package.json
│   ├── tsconfig.json
│   └── vite.config.ts
├── backend/
│   ├── src/
│   │   └── release_radar/
│   │       ├── api/
│   │       │   ├── handler.py          # API Gateway HTTP API v2 Lambda entrypoint & router
│   │       │   └── routes/             # releases.py, tracked_tv.py, tracked_games.py, artists.py, sync.py
│   │       ├── ingestion/
│   │       │   ├── handler.py          # EventBridge Scheduler & async Force Refresh Lambda entrypoint
│   │       │   ├── orchestrator.py     # End-to-end sync coordinator, lock manager & stats collector
│   │       │   └── dedup.py            # Canonical artist/title normalization, date-window & barcode merger
│   │       ├── providers/
│   │       │   ├── base.py             # MusicReleaseProvider Protocol (extensible for Bandcamp RSS, etc.)
│   │       │   ├── spotify.py          # OAuth refresh + artist discovery + album/single detection
│   │       │   ├── musicbrainz.py      # 1 req/s rate-limited MBID resolver & release-group fetcher
│   │       │   ├── discogs.py          # 60 req/min PAT client, artist resolver & release fetcher
│   │       │   ├── bandcamp_rss.py     # Ready-to-extend stub implementing MusicReleaseProvider
│   │       │   ├── tmdb.py             # TV show search & next_episode_to_air / season date poller
│   │       │   └── igdb.py             # Twitch client_credentials auth & IGDB v4 games search/release poller
│   │       ├── db/
│   │       │   ├── models.py           # Typed domain & DynamoDB serialization models
│   │       │   └── repository.py       # Single-table Queries, idempotent UpdateItems, BatchWrites
│   │       └── common/
│   │           ├── config.py           # Environment variables & constants
│   │           ├── logging.py          # Structured JSON CloudWatch logging
│   │           ├── rate_limit.py       # Monotonic token-bucket / header-aware rate limiters & retry backoff
│   │           └── ssm.py              # Cached SSM SecureString loader & Spotify token rotation helper
│   ├── tests/
│   │   ├── unit/                       # Deduplication, date-bucketing, rate-limiter, and provider parser tests
│   │   └── integration/                # Moto-backed DynamoDB single-table & API handler tests
│   └── pyproject.toml
├── scripts/
│   └── seed-ssm-secrets.sh             # Out-of-band SSM SecureString seeder (never in TF state)
├── infra/
│   ├── README.md                       # AWS SSO, bootstrap, OIDC, secrets & custom-domain runbook
│   ├── bootstrap/                      # One-time S3 state bucket, workload boundary & GitHub OIDC
│   │   └── tests/                      # Mock-provider bootstrap tests
│   ├── environments/
│   │   └── prod/
│   │       ├── backend.tf              # Remote S3 backend with native S3 lockfile (use_lockfile = true)
│   │       ├── main.tf                 # Module composition (eu-west-2 default; us-east-1 ACM for CloudFront)
│   │       ├── variables.tf
│   │       ├── outputs.tf              # CloudFront URL, API URL, Cognito User Pool/Client IDs
│   │       └── tests/                  # Mock-provider prod tests
│   └── modules/
│       ├── dynamodb/                   # Single table (PAY_PER_REQUEST), GSI1, GSI2, PITR, TTL
│       ├── cognito_auth/               # Locked-down single-user Pool + App Client + owner user
│       ├── custom_domain/              # Optional Route 53 + ACM (us-east-1 CF + eu-west-2 API)
│       ├── frontend_cdn/               # Private S3 bucket, CloudFront distribution, OAC, security headers
│       ├── api_lambda/                 # API Gateway HTTP API, JWT Authorizer, API Lambda, least-privilege IAM
│       ├── ingestion_pipeline/         # Ingestion Lambda, EventBridge Scheduler, SQS DLQ, CloudWatch Alarms, IAM
│       └── github_oidc/                # IAM OIDC trust roles (deploy + PR plan)
└── README.md
```

---

## Prerequisites & Setup Requirements

### 1. External Developer Accounts & API Credentials

All secret values are populated once into **AWS SSM Parameter Store (`SecureString`)** via AWS CLI (under an SSO session) after Terraform creates the parameter shells—never committed to Git or `.tfvars`.

| Service | Required Credential(s) | Purpose & Notes |
| :--- | :--- | :--- |
| **Spotify Web API** | `Client ID`, `Client Secret`, `Refresh Token` | Create an app in the [Spotify Developer Dashboard](https://developer.spotify.com/dashboard). Run a one-time OAuth 2.0 Authorization Code exchange requesting `user-follow-read` and `user-top-read` scopes to obtain the initial `refresh_token`. |
| **MusicBrainz API** | Custom `User-Agent` string (no API key required) | Per MusicBrainz policy, every request must include a descriptive `User-Agent` such as `ReleaseRadar/1.0.0 ( https://github.com/<owner>/release-radar )` and strictly obey `<= 1 req/sec`. |
| **Discogs API** | `Personal Access Token` + unique `User-Agent` | Generate a Personal Access Token under *Discogs Settings -> Developers*. Authenticated requests allow up to `60 req/min`. |
| **TMDB API (v3)** | `API Read Access Token` (Bearer token) | Request a free non-commercial developer API key in *TMDB Account Settings -> API* for in-app TV search and episode/season air-date checks. |
| **IGDB / Twitch API** | Twitch `Client ID` & `Client Secret` *(Optional at launch)* | Register an application in the [Twitch Developer Console](https://dev.twitch.tv/console) (2FA required). The backend exchanges these via `client_credentials` for an IGDB Bearer token. If left unconfigured initially, the `Games` tab renders cleanly in placeholder-ready mode. |

### 2. AWS Account, IAM Identity Center (SSO), & GitHub OIDC

- **Zero Static IAM Keys Policy:** Do **not** create IAM Users or long-lived `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` credentials.
- **Local Operations via IAM Identity Center:**
  1. Enable **AWS IAM Identity Center (SSO)** in your AWS account and assign an administrative/deployment permission set to your personal SSO user.
  2. Configure AWS CLI v2 (`aws configure sso`) and authenticate prior to local Terraform or SSM commands via `aws sso login --profile release-radar`.
- **CI/CD via GitHub Actions OIDC:**
  1. Register GitHub's OIDC provider (`https://token.actions.githubusercontent.com`, audience `sts.amazonaws.com`) in AWS IAM.
  2. Bind the deployment IAM Role trust policy strictly to `token.actions.githubusercontent.com:sub` matching `repo:<github-owner>/release-radar:ref:refs/heads/main` (for apply/deploy) and pull-request read-only plan roles if desired.
- **Terraform State Backend:**
  - Pre-create (or run the one-time bootstrap config under SSO) a private, versioned, KMS/SSE-S3 encrypted S3 bucket for Terraform remote state using Terraform `>= 1.10` native S3 state locking (`use_lockfile = true`).
- **Local Toolchain (for development):**
  - Terraform `>= 1.10`
  - AWS CLI `>= 2.15`
  - Python `3.12` (with `uv` or `pip`)
  - Node.js `>= 22` and `npm`

---

## Estimated Monthly AWS Cost (Personal Single-User Usage)

Assumptions for a single personal user:
- ~300 PWA loads/month, ~100 API calls/day (~3,000/month).
- 1 daily scheduled ingestion run + ~15 manual "Force Refresh" runs/month (~45 runs/month, ~3–5 minutes at 256 MB arm64 Lambda).
- ~150 tracked artists, ~30 tracked TV shows, ~15 tracked games, ~2,000 release records (< 10 MB total DynamoDB size).

| AWS Service | Configuration | Free Tier / Pricing Basis | Est. Monthly Cost |
| :--- | :--- | :--- | :--- |
| **AWS SSM Parameter Store** | 8 Standard `SecureString` parameters (`alias/aws/ssm` KMS key) | Standard parameters & default AWS KMS key are free (vs. ~£0.32/secret/mo in Secrets Manager) | **£0.00** (`$0.00`) |
| **Amazon CloudFront** | Global CDN + OAC (< 1 GB transfer, < 15k HTTPS reqs/mo) | Always-Free tier includes 1 TB data transfer out & 10M HTTP/HTTPS requests/month | **£0.00** (`$0.00`) |
| **Amazon S3** | Frontend static assets (< 20 MB) + Terraform state (< 5 MB) | Pennies per GB (`~£0.018/GB-mo`) + negligible GETs cached by CloudFront | **< £0.01** (`<$0.01`) |
| **Amazon Cognito** | 1 Monthly Active User (Lite / Essentials tier) | First 10,000 MAUs Always-Free | **£0.00** (`$0.00`) |
| **Amazon API Gateway** | HTTP API v2 (~3,000 requests/month) | ~£0.80 (`$1.00`) per 1,000,000 requests (free for first 12 months up to 1M/mo) | **< £0.01** (`<$0.01`) |
| **AWS Lambda** | Python 3.12 `arm64` (API + Ingestion, < 3,500 GB-s/month) | Always-Free tier includes 1M requests & 400,000 GB-seconds every month | **£0.00** (`$0.00`) |
| **Amazon EventBridge Scheduler** | 31 scheduled invocations/month | Always-Free tier includes 14,000,000 invocations/month | **£0.00** (`$0.00`) |
| **Amazon SQS (DLQ)** | Standard queue (< 100 failed messages/month) | Always-Free tier includes 1,000,000 requests/month | **£0.00** (`$0.00`) |
| **Amazon DynamoDB** | Single table, `PAY_PER_REQUEST` + **PITR enabled** (< 10 MB data) | 25 GB storage Always-Free; On-Demand RRU/WRU pennies per million; PITR ~£0.16/GB-mo on 0.01 GB | **~£0.01** (`~$0.01`) |
| **Amazon CloudWatch** | Lambda JSON logs (14-day retention, < 100 MB/mo) + 1 DLQ alarm | Always-Free tier includes 5 GB log ingestion/storage & 10 standard alarms | **£0.00** (`$0.00`) |
| **Estimated Total** | **Full Production Serverless Stack** | **Near-zero / Free-Tier covered** | **~£0.02 / month** (`~$0.02 / month`) |

---

## Phased Implementation Roadmap

### Phase 1: Foundation & Architecture *(Completed)*
- [x] Define end-to-end serverless AWS architecture, security posture, and cost model (`README.md`).
- [x] Specify single-table DynamoDB schema (`PK`/`SK` + GSIs), HTTP API route contract, and provider rate-limiting/deduplication rules (`docs/architecture.md`).
- [x] **Review & Sign-Off** before scaffolding infrastructure or application code.

### Phase 2: Terraform Infrastructure & GitHub OIDC *(Authored & Statically Validated)*
- [x] Scaffold modular `/infra` directory (`dynamodb`, `cognito_auth`, `custom_domain`, `frontend_cdn`, `api_lambda`, `ingestion_pipeline`, `github_oidc`) targeting **`eu-west-2` (London)** by default (with `us-east-1` ACM alias for CloudFront when a custom domain is enabled) and remote S3 backend (`use_lockfile = true`).
- [x] Enforce strict least-privilege IAM policies + workload permissions boundary per Lambda, with secrets kept 100% out of Terraform state via [`scripts/seed-ssm-secrets.sh`](./scripts/seed-ssm-secrets.sh).
- [x] Configure private S3 + CloudFront OAC, locked-down Cognito User Pool, EventBridge Scheduler + SQS DLQ, and `.github/workflows/{ci,deploy}.yml` using OIDC role assumption.
- [x] Statically validate (`terraform fmt -check`, `terraform validate`, `terraform test` with mock providers); first AWS `bootstrap` & `prod` apply pending by owner (see [`infra/README.md`](./infra/README.md)).

### Phase 3: Backend Ingestion Engine & HTTP API *(Completed — Python 3.12 `stdlib + boto3`)*
- [x] Implement DynamoDB repository layer, SSM secret loader, and structured logging.
- [x] Build the extensible `MusicReleaseProvider` interface plus **Spotify** (artist discovery + releases), **MusicBrainz** (1 req/s rate-limited MBID resolver + release-groups), **Discogs** (60 req/min PAT artist resolver + releases), and a **Bandcamp RSS** provider implementation.
- [x] Implement the 3-stage music release deduplicator (artist/title normalization, barcode + fuzzy date-window matching, source badge unioning, and user-state-preserving idempotent upserts).
- [x] Implement **TMDB** search & `next_episode_to_air` / season air-date ingestion and **IGDB** games search & release-date ingestion.
- [x] Build API Gateway HTTP API handlers (`/v1/releases`, `PATCH /v1/releases/{id}`, `/v1/search/{tv,games}`, `/v1/tracked/{tv,games}`, `/v1/artists`, `/v1/sync`, `/v1/sync/status`) with unit, end-to-end integration, and `moto` AWS tests.

### Phase 4: Mobile-First PWA Frontend (React + Vite + TypeScript) *(Next Phase)*
- [ ] Scaffold Vite + React + TypeScript + Tailwind PWA with installable manifest, offline app-shell caching, and Cognito SRP sign-in screen.
- [ ] Build the unified chronological feed grouped by **This Week**, **Next 30 Days**, **Recently Dropped (Last 14 Days)**, and **Later** with sticky filter chips (`All`, `Music`, `TV`, `Games`).
- [ ] Build release cards featuring cover artwork, multi-source detection badges (`Spotify`, `MusicBrainz`, `Discogs`), deep links, and optimistic **Mark as Seen / Dismiss** toggles.
- [ ] Build the **Manage Tracked Shows & Games** view with debounced TMDB/IGDB search, one-tap `+ Track` / `Remove` actions, and a **Force Refresh** sync status indicator.
