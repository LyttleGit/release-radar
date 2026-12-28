"""Cached AWS SSM Parameter Store SecureString loader and Spotify token updater."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Sequence
from typing import Any

UNCONFIGURED_SENTINEL = "UNCONFIGURED"


def _create_default_ssm_client(region_name: str) -> Any:
    import boto3

    return boto3.client("ssm", region_name=region_name)


def _normalize_secret_value(raw_value: str | None) -> str | None:
    if raw_value is None:
        return None
    cleaned = raw_value.strip()
    if not cleaned or cleaned == UNCONFIGURED_SENTINEL:
        return None
    return cleaned


class SsmSecretStore:
    """Loads SecureString secrets under `<ssm_prefix>/*` with warm-Lambda caching."""

    def __init__(
        self,
        ssm_prefix: str,
        *,
        region_name: str = "eu-west-2",
        ssm_client: Any | None = None,
        cache_ttl_seconds: float = 300.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._prefix = ssm_prefix.rstrip("/")
        self._region_name = region_name
        self._client = ssm_client
        self._cache_ttl = cache_ttl_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[str | None, float]] = {}

    def _get_client(self) -> Any:
        if self._client is None:
            self._client = _create_default_ssm_client(self._region_name)
        return self._client

    def full_parameter_name(self, relative_path: str) -> str:
        rel = relative_path.lstrip("/")
        return f"{self._prefix}/{rel}"

    def get_secret(self, relative_path: str, *, force_refresh: bool = False) -> str | None:
        """Fetch a single SecureString parameter; returns None if missing or UNCONFIGURED."""
        results = self.get_secrets([relative_path], force_refresh=force_refresh)
        return results.get(relative_path.lstrip("/"))

    def get_secrets(
        self,
        relative_paths: Sequence[str],
        *,
        force_refresh: bool = False,
    ) -> dict[str, str | None]:
        """Batch-fetch multiple relative parameter paths under `<ssm_prefix>`."""
        normalized_rels = [p.lstrip("/") for p in relative_paths]
        now = self._clock()
        resolved: dict[str, str | None] = {}
        missing_rels: list[str] = []

        with self._lock:
            for rel in normalized_rels:
                if not force_refresh and rel in self._cache:
                    cached_val, expires_at = self._cache[rel]
                    if now < expires_at:
                        resolved[rel] = cached_val
                        continue
                missing_rels.append(rel)

        if not missing_rels:
            return resolved

        client = self._get_client()
        fetched: dict[str, str | None] = {}

        # AWS SSM GetParameters accepts at most 10 names per call.
        for idx in range(0, len(missing_rels), 10):
            chunk_rels = missing_rels[idx : idx + 10]
            full_to_rel = {self.full_parameter_name(rel): rel for rel in chunk_rels}
            resp = client.get_parameters(
                Names=list(full_to_rel.keys()),
                WithDecryption=True,
            )
            for param in resp.get("Parameters", []):
                name = param.get("Name")
                if not isinstance(name, str):
                    continue
                fetched_rel = full_to_rel.get(name)
                if fetched_rel is not None:
                    fetched[fetched_rel] = _normalize_secret_value(param.get("Value"))

            for invalid_name in resp.get("InvalidParameters", []):
                if not isinstance(invalid_name, str):
                    continue
                invalid_rel = full_to_rel.get(invalid_name)
                if invalid_rel is not None:
                    fetched[invalid_rel] = None

            for rel in chunk_rels:
                fetched.setdefault(rel, None)

        expires_at = self._clock() + self._cache_ttl
        with self._lock:
            for rel, val in fetched.items():
                self._cache[rel] = (val, expires_at)
                resolved[rel] = val

        return resolved

    def put_spotify_refresh_token(self, new_refresh_token: str) -> None:
        """Persist a rotated Spotify OAuth2 refresh token back to SSM SecureString.

        Matches the Ingestion Lambda's narrow `ssm:PutParameter` IAM permission
        scoped strictly to `<ssm_prefix>/spotify/refresh_token`.
        """
        cleaned = new_refresh_token.strip()
        if not cleaned:
            raise ValueError("new_refresh_token must not be empty")

        rel = "spotify/refresh_token"
        full_name = self.full_parameter_name(rel)
        self._get_client().put_parameter(
            Name=full_name,
            Value=cleaned,
            Type="SecureString",
            Overwrite=True,
        )
        with self._lock:
            self._cache[rel] = (cleaned, self._clock() + self._cache_ttl)

    def invalidate(self) -> None:
        """Clear the in-memory parameter cache."""
        with self._lock:
            self._cache.clear()
