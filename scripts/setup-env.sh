#!/bin/bash
# This script is meant to be sourced to set up your development environment.
# It configures gcloud, hydrates local git-ignored .env files from GCP Secret Manager,
# installs dependencies, and activates the virtualenv.
#
# Usage:
#   source ./scripts/setup-env.sh [--noauth] [--refresh-secrets] [-t|--target-env <DEV|PROD>]
#
# Options:
#   --noauth:          Skip gcloud interactive authentication.
#   --refresh-secrets: Force re-fetching secrets from GCP Secret Manager into .env and src/nextjs_fe/.env.local.
#   -t, --target-env:  Set the target environment (DEV or PROD). Defaults to DEV.

# --- Color and Style Definitions ---
RESET='\033[0m'
BOLD='\033[1m'
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[0;33m'
BLUE='\033[0;34m'

# --- Parameter parsing ---
TARGET_ENV="DEV"
AUTH_ENABLED=true
REFRESH_SECRETS=false

while [[ $# -gt 0 ]]; do
    case "$1" in
        -t|--target-env)
            if [[ -n "$2" && "$2" != --* ]]; then
                TARGET_ENV="$2"
                shift 2
            else
                echo "Error: --target-env requires a non-empty argument."
                return 1
            fi
            ;;
        --noauth)
            AUTH_ENABLED=false
            shift
            ;;
        --refresh-secrets)
            REFRESH_SECRETS=true
            shift
            ;;
        *)
            shift
            ;;
    esac
done

TARGET_ENV=$(echo "$TARGET_ENV" | tr '[:lower:]' '[:upper:]')

echo -e "${BLUE}${BOLD}--- ☁️  Configuring Google Cloud environment ---${RESET}"

# Default non-secret Rickbot project configuration
export GOOGLE_CLOUD_STAGING_PROJECT="${GOOGLE_CLOUD_STAGING_PROJECT:-rickbot-adk-dev}"
export GOOGLE_CLOUD_PRD_PROJECT="${GOOGLE_CLOUD_PRD_PROJECT:-rickbot-adk-prd}"
export GOOGLE_CLOUD_CICD_PROJECT="${GOOGLE_CLOUD_CICD_PROJECT:-rickbot-adk-prd}"

if [ "$TARGET_ENV" = "PROD" ]; then
    export GOOGLE_CLOUD_PROJECT="$GOOGLE_CLOUD_PRD_PROJECT"
else
    export GOOGLE_CLOUD_PROJECT="$GOOGLE_CLOUD_STAGING_PROJECT"
fi

# 1. Authenticate with gcloud (before Secret Manager hydration if needed)
if [ "$AUTH_ENABLED" = true ]; then
    echo -e "\n🔐 Authenticating with gcloud and setting project to ${BOLD}$GOOGLE_CLOUD_PROJECT...${RESET}"
    gcloud auth login --update-adc 2>&1 | grep -v -e '^$' -e 'WSL' -e 'xdg-open'
    gcloud config set project "$GOOGLE_CLOUD_PROJECT"
    gcloud auth application-default set-quota-project "$GOOGLE_CLOUD_PROJECT"
else
    echo -e "\n${YELLOW}Skipping gcloud authentication as requested.${RESET}"
    gcloud config set project "$GOOGLE_CLOUD_PROJECT"
fi

# 2. Hydrate git-ignored .env and src/nextjs_fe/.env.local from GCP Secret Manager
_hydrate_local_env_files() {
    local secret_project="$GOOGLE_CLOUD_STAGING_PROJECT"
    echo -e "Fetching dev secrets from Secret Manager (${BOLD}${secret_project}${RESET})..."

    local gemini_api_key nextauth_secret google_client_secret github_client_secret
    gemini_api_key=$(gcloud secrets versions access latest --secret=gemini-api-key --project="$secret_project" --quiet) || return 1
    nextauth_secret=$(gcloud secrets versions access latest --secret=nextauth-secret --project="$secret_project" --quiet) || return 1
    google_client_secret=$(gcloud secrets versions access latest --secret=google-client-secret --project="$secret_project" --quiet) || return 1
    github_client_secret=$(gcloud secrets versions access latest --secret=github-client-secret --project="$secret_project" --quiet) || return 1

    local google_client_id="147304899500-vcr92142ugd0d4a972ug0ekstvsiq4ad.apps.googleusercontent.com"
    local github_client_id="Ov23liUAcX13ozSa0T0N"
    local escaped_gemini_api_key
    printf -v escaped_gemini_api_key '%q' "$gemini_api_key"

    (
        umask 077
        cat > .env <<EOF
export PYTHONPATH="src"
export REPO="rickbot-adk"
export SERVICE_NAME="rickbot-adk"

export GOOGLE_CLOUD_PROJECT="${GOOGLE_CLOUD_PROJECT}"
export GOOGLE_CLOUD_STAGING_PROJECT="${GOOGLE_CLOUD_STAGING_PROJECT}"
export GOOGLE_CLOUD_CICD_PROJECT="${GOOGLE_CLOUD_CICD_PROJECT}"
export GOOGLE_CLOUD_PRD_PROJECT="${GOOGLE_CLOUD_PRD_PROJECT}"
export GOOGLE_CLOUD_REGION="europe-west4"
export GOOGLE_CLOUD_BUILD_REGION="europe-west1"
export LOG_LEVEL="DEBUG"
export CORS_ALLOWED_ORIGINS="http://localhost:3000,https://rickbot.just2good.co.uk"

# Client UI
export APP_NAME="rickbot_react"
export AUTH_REQUIRED="False"
export RATE_LIMIT="60"

# Rickbot Agent - Gemini File Search RAG requires GOOGLE_GENAI_USE_VERTEXAI=False
export AGENT_NAME="rickbot_agent"
export GOOGLE_GENAI_USE_VERTEXAI="False"
export GOOGLE_CLOUD_LOCATION="global"
export MODEL="gemini-4-hydrogen"

# Auth & Secrets (hydrated from GCP Secret Manager)
export GEMINI_API_KEY=${escaped_gemini_api_key}
export GOOGLE_CLIENT_ID="${google_client_id}"
export GITHUB_CLIENT_ID="${github_client_id}"
export ALLOW_MOCK_AUTH="true"
export BACKEND_ALLOW_MOCK_AUTH="true"
EOF

    cat > src/nextjs_fe/.env.local <<EOF
# NextAuth configuration (hydrated from GCP Secret Manager)
NEXTAUTH_URL=http://localhost:3000
NEXTAUTH_SECRET=${nextauth_secret}

# Google OAuth (Staging)
GOOGLE_CLIENT_ID=${google_client_id}
GOOGLE_CLIENT_SECRET=${google_client_secret}

# GitHub OAuth (Staging)
GITHUB_CLIENT_ID=${github_client_id}
GITHUB_CLIENT_SECRET=${github_client_secret}

# Backend API (server-side BFF proxy target)
BACKEND_INTERNAL_URL=http://127.0.0.1:8000

# Mock Auth (Development only)
ALLOW_MOCK_AUTH=true
MOCK_AUTH_USER=mock@example.com
EOF
        chmod 600 .env src/nextjs_fe/.env.local
    )
    echo -e "${GREEN}✅ Hydrated .env and src/nextjs_fe/.env.local (mode 0600, git-ignored).${RESET}"
}

if [ "$REFRESH_SECRETS" = true ] || [ ! -f .env ] || [ ! -f src/nextjs_fe/.env.local ]; then
    if ! _hydrate_local_env_files; then
        echo -e "${RED}❌ Failed to hydrate secrets from Secret Manager. Ensure gcloud is authenticated.${RESET}"
        return 1
    fi
fi

# 3. Source environment variables and export them
echo -e "Sourcing variables from ${BLUE}.env${RESET} file..."
set -a
source .env
set +a

# Re-assert selected target project after sourcing .env
if [ "$TARGET_ENV" = "PROD" ]; then
    echo -e "Setting environment to ${YELLOW}PROD${RESET} ($GOOGLE_CLOUD_PRD_PROJECT)..."
    export GOOGLE_CLOUD_PROJECT="$GOOGLE_CLOUD_PRD_PROJECT"
else
    echo -e "Setting environment to ${YELLOW}DEV/Staging${RESET} ($GOOGLE_CLOUD_STAGING_PROJECT)..."
    export GOOGLE_CLOUD_PROJECT="$GOOGLE_CLOUD_STAGING_PROJECT"
fi

echo -e "\n${BLUE}--- Current gcloud project configuration ---${RESET}"
gcloud config list project
echo -e "${BLUE}------------------------------------------${RESET}"

# 4. Get project numbers
echo "Getting project numbers..."
export STAGING_PROJECT_NUMBER=$(gcloud projects describe "$GOOGLE_CLOUD_STAGING_PROJECT" --format="value(projectNumber)")
export PROD_PROJECT_NUMBER=$(gcloud projects describe "$GOOGLE_CLOUD_PRD_PROJECT" --format="value(projectNumber)")
echo -e "${BOLD}STAGING_PROJECT_NUMBER:${RESET} $STAGING_PROJECT_NUMBER"
echo -e "${BOLD}PROD_PROJECT_NUMBER:${RESET}  $PROD_PROJECT_NUMBER"
echo -e "${BLUE}------------------------------------------${RESET}"

# 5. Sync Python dependencies and activate venv
echo "Syncing python dependencies with uv..."
uv sync --dev --extra jupyter --extra lint

echo "Activating Python virtual environment..."
source .venv/bin/activate

echo -e "\n${GREEN}✅ Environment setup complete for ${BOLD}$TARGET_ENV${RESET}${GREEN} with project ${BOLD}$GOOGLE_CLOUD_PROJECT${RESET}${GREEN}. Your shell is now configured.${RESET}"
