SHELL := /bin/bash

# Hide unwanted messages - to use, just add ${GREP_FILTER} to any command
GREP_FILTER = 2>&1 | grep -v -e '^$$' -e 'WSL' -e 'xdg-open'

# Install dependencies using uv package manager
install:
	@command -v uv >/dev/null 2>&1 || { echo "uv is not installed. Installing uv..."; curl -LsSf https://astral.sh/uv/0.6.12/install.sh | sh; source $HOME/.local/bin/env; }
	uv sync --dev --extra jupyter

# Launch local dev playground
adk-playground:
	@echo "================================================================================="
	@echo "| 🚀 Starting your agent playground...                                          |"
	@echo "|                                                                               |"
	@echo "| 🔍 Select your required agent and then interact                               |"
	@echo "================================================================================="
	uv run adk web --port 8501 src

docker-adk: docker-clean
	@echo "================================================================================="
	@echo "| 🚀 Launching ADK in Docker                                                    |"
	@echo "================================================================================="
	MOCK_AUTH_USER="mock.user@example.com" docker compose up adk ${GREP_FILTER}

docker-clean:
	@echo "================================================================================="
	@echo "| 🚀 Cleaning orphaned containers                                               |"
	@echo "================================================================================="
	docker compose down --remove-orphans

docker-frontend: docker-clean
	@echo "================================================================================="
	@echo "| 🚀 Launching React Frontend in Docker                                        |"
	@echo "| 🌐 Frontend available at http://localhost:3000                               |"
	@echo "================================================================================="
	docker compose up -d frontend

docker-backend: docker-clean
	@echo "================================================================================="
	@echo "| 🚀 Launching API and Backend in Docker                                       |"
	@echo "| 🌐 Available at http://localhost:8080                                        |"
	@echo "================================================================================="
	docker compose up -d backend

docker-front-and-back: docker-clean
	@echo "================================================================================="
	@echo "| 🚀 Launching all services in Docker                                           |"
	@echo "| 🌐 Frontend available at http://localhost:3000                                |"
	@echo "| ⏳ The backend takes a while to start up.                                     |"
	@echo "|     So refresh the frontend after a few seconds.                              |"
	@echo "================================================================================="
	docker compose up -d backend frontend

docker-unified: docker-clean
	@echo "================================================================================="
	@echo "| 🚀 Launching Unified Container (Frontend + Backend)                           |"
	@echo "| 🌐 Available at http://localhost:8080                                         |"
	@echo "================================================================================="
	docker compose up -d --build unified

# Run unit tests
test: install
	@test -n "$(GOOGLE_CLOUD_PROJECT)" || (echo "Error: GOOGLE_CLOUD_PROJECT is not set. Setup environment before running tests" && exit 1)
	uv run pytest src/tests/unit

# Run unit and integration tests (takes a little longer)
test-all: install
	@test -n "$(GOOGLE_CLOUD_PROJECT)" || (echo "Error: GOOGLE_CLOUD_PROJECT is not set. Setup environment before running tests" && exit 1)
	uv run pytest src/tests/unit && uv run pytest src/tests/integration

# Launch Next.js React UI
react-ui:
	cd src/nextjs_fe && npm run dev

# Run frontend UI tests
test-ui:
	cd src/nextjs_fe && npm test

# Run code quality checks (codespell, ruff, mypy)
lint:
	@echo "Running code quality checks..."
	uv sync --dev --extra jupyter --extra lint 
	uv run codespell -s
	uv run ruff check . --diff
	uv run mypy --no-incremental .

# Tier 1 deterministic gate (lint + Python unit tests + Next.js Jest tests)
check:
	uv run --no-sync codespell -s
	uv run --no-sync ruff check . --diff
	uv run --no-sync mypy --no-incremental .
	GOOGLE_CLOUD_PROJECT=rickbot-adk-dev uv run --no-sync pytest src/tests/unit
	npm --prefix src/nextjs_fe test -- --watchAll=false

# Tier 1.5 semantic rubric check (Gemini Decisions API)
RUBRIC_SCRIPT ?= $(HOME)/.gemini/config/skills/tiered-rubric-loop/scripts/eval_rubric.py

rubric:
	@test -f "$(RUBRIC_SCRIPT)" || (echo "Error: Rubric script not found at $(RUBRIC_SCRIPT). Override with RUBRIC_SCRIPT=/path/to/eval_rubric.py" && exit 1)
	uv run "$(RUBRIC_SCRIPT)" --spec docs/RUBRIC.md --json

# Live agent evaluations (uses Gemini Platform ADC or GEMINI_API_KEY)
eval:
	GOOGLE_CLOUD_PROJECT=rickbot-adk-dev uv run --no-sync pytest -m eval src/tests/evals

# Deploy infrastructure using Terraform
terraform:
	@echo "Running Terraform init and plan..."
	@(cd "deployment/terraform" && terraform init && terraform plan -var-file="vars/env.tfvars" -out=out.tfplan)	
	@echo "Terraform plan complete. Review the output above."
	@echo -n "Do you want to apply this plan? [y/n] " && read REPLY; \
	echo "(DEBUG: You entered '$$REPLY')"; \
	case "$$REPLY:-'n'" in \
		[Yy]*) \
			echo "Applying Terraform plan..."; \
			cd "deployment/terraform"; \
			terraform apply "out.tfplan";; \
		*) \
			echo "Terraform apply cancelled.";; \
	esac

api:
	@echo "================================================================================="
	@echo "| 🚀 Launching API frontend...                                                  |"
	@echo "|                                                                               |"
	@echo "| 📄 See docs at /docs                                                          |"
	@echo "================================================================================="
	# Using 'fastapi dev' for development with auto-reloading. For production, 'uvicorn' would be used directly.
	BACKEND_ALLOW_MOCK_AUTH=true uv run fastapi dev src/main.py
