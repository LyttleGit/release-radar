"""Environment configuration for API and Ingestion Lambda functions."""

from __future__ import annotations

import os
from dataclasses import dataclass

DEFAULT_USER_AGENT = "ReleaseRadar/0.1.0 ( https://github.com/LyttleGit/release-radar )"


@dataclass(frozen=True)
class AppConfig:
    """Runtime configuration populated from Lambda environment variables."""

    table_name: str
    ssm_prefix: str
    owner_user_id: str
    ingestion_function_name: str
    http_user_agent: str
    environment: str
    log_level: str
    aws_region: str

    @classmethod
    def from_env(cls) -> AppConfig:
        return cls(
            table_name=os.environ.get("TABLE_NAME", "release-radar-prod"),
            ssm_prefix=os.environ.get("SSM_PREFIX", "/release-radar/prod").rstrip("/"),
            owner_user_id=os.environ.get("OWNER_USER_ID", "").strip(),
            ingestion_function_name=os.environ.get(
                "INGESTION_FUNCTION_NAME", "release-radar-prod-ingestion"
            ),
            http_user_agent=os.environ.get("HTTP_USER_AGENT", DEFAULT_USER_AGENT).strip()
            or DEFAULT_USER_AGENT,
            environment=os.environ.get("ENVIRONMENT", "prod"),
            log_level=os.environ.get("LOG_LEVEL", "INFO").upper(),
            aws_region=os.environ.get("AWS_REGION")
            or os.environ.get("AWS_DEFAULT_REGION")
            or "eu-west-2",
        )
