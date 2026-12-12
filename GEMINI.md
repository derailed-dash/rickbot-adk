# Project: Rickbot-ADK

## Session Environment Check

Local secrets are hydrated from **GCP Secret Manager** into git-ignored `.env` and `src/nextjs_fe/.env.local` via [`scripts/setup-env.sh`](scripts/setup-env.sh) (pass `--refresh-secrets` to re-fetch).

Before running live GCP commands, integration tests, or Terraform:
1. Check `printenv GOOGLE_CLOUD_PROJECT`.
2. Ensure it is set to a Rickbot project (`rickbot-adk-dev` for dev/staging or `rickbot-adk-prd` for prod).
3. If unset, source `scripts/setup-env.sh` (or `source scripts/setup-env.sh --noauth`). Offline unit tests only require `GOOGLE_CLOUD_PROJECT=rickbot-adk-dev`.

## Project Overview

**Rickbot-ADK** is a multi-personality AI chatbot built with **Google Gemini**, the **Agent Development Kit (ADK)**, **FastAPI**, and a **Next.js / React (MUI)** frontend.

- **Deployment**: Unified Cloud Run container (`Dockerfile.unified`, Next.js on `:8080` proxying `/api/*` to FastAPI on `127.0.0.1:8000`), managed via Terraform ([`deployment/terraform/`](deployment/terraform/)) and Cloud Build ([`.cloudbuild/`](.cloudbuild/)).
- **Auth & RBAC**: Google and GitHub OAuth via NextAuth, with user/persona tiers stored in **Firestore**.
- **RAG & Artifacts**: Direct read-only cross-project Firestore portfolio tools (`dazbo-portfolio`, 5-min in-memory cache) for `Dazbo` via Gemini Platform ADC (`GOOGLE_GENAI_USE_VERTEXAI=True`), and GCS / in-memory ADK `ArtifactService` for multimodal uploads.

## Repository Layout

- `src/main.py` — FastAPI application (`/personas`, `/chat`, `/chat_stream`, `/artifacts/{filename}`), RBAC, rate limiting, and SSE streaming.
- `src/rickbot_agent/` — ADK agent factories, personas (`data/personalities.yaml` & `data/system_prompts/`), auth/middleware, Firestore & ADK services, and custom tools.
- `src/rickbot_utils/` — Configuration, logging, rate-limit key resolution, and Secret Manager helpers.
- `src/nextjs_fe/` — Next.js / React frontend and Jest UI tests (`src/nextjs_fe/__tests__/`).
- `src/tests/` — Python `pytest` unit (`src/tests/unit/`) and integration (`src/tests/integration/`) suites.
- `notebooks/` — Prototyping, File Search Store management, and evaluation notebooks.
- `deployment/terraform/` & `.cloudbuild/` — GCP infrastructure and CI/CD pipelines.

## Common Commands

- `make api` — Run FastAPI locally with mock auth enabled (`http://localhost:8000/docs`).
- `make react-ui` — Run the Next.js frontend locally (`http://localhost:3000`).
- `make docker-unified` — Build and run the unified container locally (`http://localhost:8080`).
- `make adk-playground` — Launch `adk web` (`http://localhost:8501`).
- `make test` / `make test-all` / `make test-ui` — Run Python unit tests, all Python tests, or Next.js Jest tests.
- `make lint` — Run `codespell`, `ruff`, and `mypy`.
- `make terraform` — Plan and optionally apply Terraform changes.

## Project Documentation

- Plan & backlog: [`TODO.md`](TODO.md)
- Architecture & design: [`docs/design.md`](docs/design.md)
- Containers & local dev: [`docs/containers.md`](docs/containers.md)
- Testing guide: [`docs/testing.md`](docs/testing.md)
- Cloud deployment: [`deployment/README.md`](deployment/README.md)
