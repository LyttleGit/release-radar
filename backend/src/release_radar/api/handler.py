"""API Gateway HTTP API v2 Lambda entrypoint and request router."""

from __future__ import annotations

import logging
import re
from typing import Any

from release_radar.api.responses import (
    ApiError,
    error_response,
    json_response,
    parse_json_body,
)
from release_radar.api.routes.artists import handle_list_artists
from release_radar.api.routes.releases import handle_get_releases, handle_patch_release
from release_radar.api.routes.sync import handle_get_sync_status, handle_trigger_sync
from release_radar.api.routes.tracked_games import (
    handle_add_tracked_game,
    handle_delete_tracked_game,
    handle_list_tracked_games,
    handle_search_games,
)
from release_radar.api.routes.tracked_tv import (
    handle_add_tracked_tv,
    handle_delete_tracked_tv,
    handle_list_tracked_tv,
    handle_search_tv,
)
from release_radar.common.config import AppConfig
from release_radar.common.http import HttpClient
from release_radar.common.logging import get_logger, log_event
from release_radar.common.ssm import SsmSecretStore
from release_radar.db.repository import ReleaseRadarRepository
from release_radar.providers.igdb import IgdbProvider
from release_radar.providers.tmdb import TmdbProvider

logger = get_logger(__name__)

_PATCH_RELEASE_RE = re.compile(r"^/v1/releases/(?P<release_id>[^/]+)$")
_DELETE_TV_RE = re.compile(r"^/v1/tracked/tv/(?P<tmdb_id>[^/]+)$")
_DELETE_GAME_RE = re.compile(r"^/v1/tracked/games/(?P<igdb_id>[^/]+)$")


def _create_default_lambda_client(region_name: str) -> Any:
    import boto3

    return boto3.client("lambda", region_name=region_name)


def _extract_request_id(event: dict[str, Any], context: Any) -> str | None:
    req_ctx = event.get("requestContext")
    if isinstance(req_ctx, dict) and req_ctx.get("requestId"):
        return str(req_ctx["requestId"])
    return getattr(context, "aws_request_id", None)


def _resolve_route_and_params(
    event: dict[str, Any],
) -> tuple[str, dict[str, str]]:
    path_params = {
        str(k): str(v)
        for k, v in (event.get("pathParameters") or {}).items()
        if v is not None
    }
    route_key = str(event.get("routeKey") or "").strip()
    if route_key and route_key != "$default":
        return route_key, path_params

    req_ctx = event.get("requestContext") or {}
    http_info = req_ctx.get("http") or {}
    method = str(http_info.get("method") or "").upper()
    raw_path = str(event.get("rawPath") or http_info.get("path") or "").rstrip("/") or "/"

    if method == "PATCH":
        m = _PATCH_RELEASE_RE.match(raw_path)
        if m:
            path_params.setdefault("release_id", m.group("release_id"))
            return "PATCH /v1/releases/{release_id}", path_params
    if method == "DELETE":
        m_tv = _DELETE_TV_RE.match(raw_path)
        if m_tv:
            path_params.setdefault("tmdb_id", m_tv.group("tmdb_id"))
            return "DELETE /v1/tracked/tv/{tmdb_id}", path_params
        m_game = _DELETE_GAME_RE.match(raw_path)
        if m_game:
            path_params.setdefault("igdb_id", m_game.group("igdb_id"))
            return "DELETE /v1/tracked/games/{igdb_id}", path_params

    return f"{method} {raw_path}", path_params


class ApiApp:
    """Testable HTTP API application container with lazy provider resolution."""

    def __init__(
        self,
        *,
        config: AppConfig | None = None,
        repository: ReleaseRadarRepository | None = None,
        ssm_store: SsmSecretStore | None = None,
        lambda_client: Any | None = None,
        http_client: HttpClient | None = None,
    ) -> None:
        self._config = config or AppConfig.from_env()
        self._repo = repository or ReleaseRadarRepository(
            self._config.table_name,
            region_name=self._config.aws_region,
        )
        self._ssm = ssm_store or SsmSecretStore(
            self._config.ssm_prefix,
            region_name=self._config.aws_region,
        )
        self._lambda_client = lambda_client
        self._http_client = http_client

    def _get_lambda_client(self) -> Any:
        if self._lambda_client is None:
            self._lambda_client = _create_default_lambda_client(self._config.aws_region)
        return self._lambda_client

    def _authenticate_user(self, event: dict[str, Any]) -> str:
        req_ctx = event.get("requestContext") or {}
        auth_ctx = req_ctx.get("authorizer") or {}
        jwt_ctx = auth_ctx.get("jwt") or {}
        claims = jwt_ctx.get("claims") or {}
        sub = str(claims.get("sub") or "").strip()

        if not sub:
            raise ApiError(
                401,
                "UNAUTHORIZED",
                "Missing authenticated Cognito JWT subject claim.",
            )

        if self._config.owner_user_id and sub != self._config.owner_user_id:
            raise ApiError(
                403,
                "FORBIDDEN",
                "Authenticated user is not authorized for this Release Radar instance.",
            )
        return sub

    def _get_tmdb_provider(self) -> TmdbProvider | None:
        # Scoped strictly to /tmdb/* per API Lambda IAM least-privilege policy.
        token = self._ssm.get_secret("tmdb/api_read_token")
        if not token:
            return None
        return TmdbProvider(
            api_read_token=token,
            user_agent=self._config.http_user_agent,
            http_client=self._http_client,
        )

    def _get_igdb_provider(self, user_id: str) -> IgdbProvider | None:
        # Scoped strictly to /igdb/* per API Lambda IAM least-privilege policy.
        secrets = self._ssm.get_secrets(
            ["igdb/twitch_client_id", "igdb/twitch_client_secret"]
        )
        cid = secrets.get("igdb/twitch_client_id")
        secret = secrets.get("igdb/twitch_client_secret")
        if not cid or not secret:
            return None
        return IgdbProvider(
            twitch_client_id=cid,
            twitch_client_secret=secret,
            user_agent=self._config.http_user_agent,
            http_client=self._http_client,
            token_cache_getter=lambda: self._repo.get_cached_token(user_id, "IGDB"),
            token_cache_setter=lambda tok, exp: self._repo.put_cached_token(
                user_id,
                "IGDB",
                access_token=tok,
                expires_at_epoch=exp,
            ),
        )

    def handle(self, event: dict[str, Any], context: Any = None) -> dict[str, Any]:
        request_id = _extract_request_id(event, context)
        try:
            user_id = self._authenticate_user(event)
            route_key, path_params = _resolve_route_and_params(event)
            query_params = {
                str(k): str(v)
                for k, v in (event.get("queryStringParameters") or {}).items()
                if v is not None
            }

            status_code, payload = self._dispatch(
                route_key=route_key,
                user_id=user_id,
                path_params=path_params,
                query_params=query_params,
                event=event,
            )
            return json_response(status_code, payload)
        except ApiError as exc:
            log_event(
                logger,
                logging.WARNING,
                "API request rejected",
                status_code=exc.status_code,
                error_code=exc.code,
                error_message=exc.message,
                request_id=request_id,
            )
            return error_response(
                exc.status_code,
                exc.code,
                exc.message,
                request_id=request_id,
            )
        except Exception:
            logger.exception("Unhandled exception in API handler")
            return error_response(
                500,
                "INTERNAL_ERROR",
                "An unexpected internal error occurred.",
                request_id=request_id,
            )

    def _dispatch(
        self,
        *,
        route_key: str,
        user_id: str,
        path_params: dict[str, str],
        query_params: dict[str, str],
        event: dict[str, Any],
    ) -> tuple[int, dict[str, Any]]:
        if route_key == "GET /v1/releases":
            return handle_get_releases(self._repo, user_id, query_params)

        if route_key == "PATCH /v1/releases/{release_id}":
            body = parse_json_body(event)
            return handle_patch_release(
                self._repo,
                user_id,
                path_params.get("release_id", ""),
                body,
            )

        if route_key == "GET /v1/search/tv":
            return handle_search_tv(
                self._repo, self._get_tmdb_provider(), user_id, query_params
            )

        if route_key == "GET /v1/tracked/tv":
            return handle_list_tracked_tv(self._repo, user_id)

        if route_key == "POST /v1/tracked/tv":
            body = parse_json_body(event)
            return handle_add_tracked_tv(
                self._repo, self._get_tmdb_provider(), user_id, body
            )

        if route_key == "DELETE /v1/tracked/tv/{tmdb_id}":
            return handle_delete_tracked_tv(
                self._repo, user_id, path_params.get("tmdb_id", "")
            )

        if route_key == "GET /v1/search/games":
            return handle_search_games(
                self._repo, self._get_igdb_provider(user_id), user_id, query_params
            )

        if route_key == "GET /v1/tracked/games":
            return handle_list_tracked_games(
                self._repo, self._get_igdb_provider(user_id), user_id
            )

        if route_key == "POST /v1/tracked/games":
            body = parse_json_body(event)
            return handle_add_tracked_game(
                self._repo, self._get_igdb_provider(user_id), user_id, body
            )

        if route_key == "DELETE /v1/tracked/games/{igdb_id}":
            return handle_delete_tracked_game(
                self._repo, user_id, path_params.get("igdb_id", "")
            )

        if route_key == "GET /v1/artists":
            return handle_list_artists(self._repo, user_id, query_params)

        if route_key == "POST /v1/sync":
            return handle_trigger_sync(
                self._repo,
                self._get_lambda_client(),
                self._config.ingestion_function_name,
                user_id,
            )

        if route_key == "GET /v1/sync/status":
            return handle_get_sync_status(self._repo, user_id)

        raise ApiError(404, "ROUTE_NOT_FOUND", f"Unsupported route: {route_key}")


_DEFAULT_APP: ApiApp | None = None


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """AWS Lambda entrypoint for API Gateway HTTP API v2."""
    global _DEFAULT_APP
    if _DEFAULT_APP is None:
        _DEFAULT_APP = ApiApp()
    return _DEFAULT_APP.handle(event, context)
