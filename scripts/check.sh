#!/usr/bin/env bash
# Run every check OpenSmith has, the same ones CI runs.
#
#   ./scripts/check.sh            all checks, including the live demo and integration tests (needs Docker)
#   ./scripts/check.sh --quick    skip Docker: lint, types, unit tests, contract tests, demo syntax
#
# Needs uv (https://docs.astral.sh/uv/) and Node.js 20+. Docker with Compose v2 for the full run.
set -euo pipefail
cd "$(dirname "$0")/.."

QUICK=0
[[ "${1:-}" == "--quick" ]] && QUICK=1

step() { printf '\n\033[1m==> %s\033[0m\n' "$1"; }

step "Install Python dependencies (uv sync)"
uv sync --frozen

step "Format check (ruff format)"
uv run ruff format --check src tests scripts

step "Lint (ruff)"
uv run ruff check src tests scripts

step "Type check (mypy, strict)"
uv run mypy

step "Unit and OFREP contract tests, with coverage (needs 95%)"
uv run pytest --cov --cov-report=term-missing --cov-fail-under=95

step "Demo shops: syntax checks"
node --check demo/shop-node/server.mjs
node --check demo/shop-web/src/app.js
uv run python -m py_compile demo/shop-python/shop.py scripts/seed.py scripts/traffic.py scripts/calibrate.py
bash -n demo.sh scripts/check.sh

if [[ $QUICK == 1 ]]; then
  step "Quick checks passed (Docker steps skipped)"
  exit 0
fi

step "Go shop: vet and build (in Docker)"
docker run --rm -v "$PWD/demo/shop-go":/src -w /src golang:1.26-alpine sh -c 'test -z "$(gofmt -l .)" && go vet ./... && go build -o /tmp/shop .'

step ".NET shop: build (in Docker)"
docker run --rm -v "$PWD/demo/shop-dotnet":/src -w /src mcr.microsoft.com/dotnet/sdk:9.0-alpine sh -c 'dotnet build -c Release -o /tmp/out && rm -rf bin obj'

step "Start the full demo (./demo.sh)"
./demo.sh

step "Integration tests against the live demo (including the browser shop in headless Chromium)"
set -a
# shellcheck disable=SC1091
source .env.demo
set +a
uv run --with "playwright==${PLAYWRIGHT_VERSION:-1.65.2}" python -m playwright install chromium
uv run --with "playwright==${PLAYWRIGHT_VERSION:-1.65.2}" pytest -m integration tests/integration -v

step "Simulated shoppers and Flagsmith's experiment result"
python3 scripts/traffic.py --visitors 300 --wait 30

step "A new Flagsmith experiment counts exactly what the shops sent"
python3 scripts/calibrate.py --runs 1 --visitors 600 --check

step "All checks passed. Stop the demo with ./demo.sh down"
