#!/usr/bin/env bash
set -euo pipefail

ENV_NAME="prod"
AWS_REGION="eu-west-2"
PROFILE="${AWS_PROFILE:-}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --env)
      ENV_NAME="$2"
      shift 2
      ;;
    --region)
      AWS_REGION="$2"
      shift 2
      ;;
    --profile)
      PROFILE="$2"
      shift 2
      ;;
    -h|--help)
      echo "Usage: $0 [--env prod] [--region eu-west-2] [--profile <aws-sso-profile>]"
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 1
      ;;
  esac
done

AWS_ARGS=(--region "$AWS_REGION")
if [[ -n "$PROFILE" ]]; then
  AWS_ARGS+=(--profile "$PROFILE")
fi

SSM_PREFIX="/release-radar/${ENV_NAME}"

PARAMS=(
  "spotify/client_id"
  "spotify/client_secret"
  "spotify/refresh_token"
  "discogs/personal_access_token"
  "tmdb/api_read_token"
  "igdb/twitch_client_id"
  "igdb/twitch_client_secret"
)

echo "Seeding SSM SecureString parameters under ${SSM_PREFIX} (region: ${AWS_REGION})"
echo "Press Enter to skip a parameter (missing parameters will be initialized as UNCONFIGURED)."
echo

UPDATED=0
INITIALIZED=0
KEPT=0

for rel_path in "${PARAMS[@]}"; do
  full_name="${SSM_PREFIX}/${rel_path}"
  printf "Enter value for %s (hidden): " "$full_name"
  read -r -s value
  echo

  if [[ -n "$value" ]]; then
    printf '%s' "$value" | aws ssm put-parameter \
      "${AWS_ARGS[@]}" \
      --name "$full_name" \
      --type "SecureString" \
      --overwrite \
      --value "file:///dev/stdin" >/dev/null
    echo "  -> Stored $full_name"
    UPDATED=$((UPDATED + 1))
  else
    if aws ssm get-parameter "${AWS_ARGS[@]}" --name "$full_name" --query "Parameter.Name" --output text >/dev/null 2>&1; then
      echo "  -> Kept existing $full_name"
      KEPT=$((KEPT + 1))
    else
      printf '%s' "UNCONFIGURED" | aws ssm put-parameter \
        "${AWS_ARGS[@]}" \
        --name "$full_name" \
        --type "SecureString" \
        --value "file:///dev/stdin" >/dev/null
      echo "  -> Initialized $full_name as UNCONFIGURED"
      INITIALIZED=$((INITIALIZED + 1))
    fi
  fi
done

echo
echo "Summary: updated=${UPDATED}, initialized_unconfigured=${INITIALIZED}, kept_existing=${KEPT}"
