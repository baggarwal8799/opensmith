#!/usr/bin/env bash
# One command for the whole demo:
#   1. start self-hosted Flagsmith (Docker),
#   2. seed it with the demo flags, segment and A/B test (scripts/seed.py),
#   3. start OpenSmith and the shop in Node.js, Python, Go, .NET and the browser.
#
#   ./demo.sh          start everything
#   ./demo.sh down     stop everything (keeps the Flagsmith data)
#   ./demo.sh reset    stop everything and delete the Flagsmith data
#
# Needs Docker with Compose v2, and Python 3.11+ for the seed script.
set -euo pipefail
cd "$(dirname "$0")"

export COMPOSE_PROJECT_NAME="${COMPOSE_PROJECT_NAME:-opensmith}"
FLAGSMITH_PORT="${FLAGSMITH_PORT:-8000}"
OPENSMITH_PORT="${OPENSMITH_PORT:-8080}"
SHOP_NODE_PORT="${SHOP_NODE_PORT:-3001}"
SHOP_PYTHON_PORT="${SHOP_PYTHON_PORT:-3002}"
SHOP_GO_PORT="${SHOP_GO_PORT:-3003}"
SHOP_WEB_PORT="${SHOP_WEB_PORT:-3004}"
SHOP_DOTNET_PORT="${SHOP_DOTNET_PORT:-3005}"
export FLAGSMITH_PORT OPENSMITH_PORT SHOP_NODE_PORT SHOP_PYTHON_PORT SHOP_GO_PORT SHOP_WEB_PORT SHOP_DOTNET_PORT

case "${1:-up}" in
  down)
    docker compose --profile app down
    exit 0
    ;;
  reset)
    docker compose --profile app down --volumes
    rm -f .env.demo
    exit 0
    ;;
  up) ;;
  *)
    echo "usage: ./demo.sh [up|down|reset]" >&2
    exit 2
    ;;
esac

echo "==> Starting self-hosted Flagsmith on http://localhost:${FLAGSMITH_PORT}"
docker compose up -d --wait flagsmith flagsmith-task-processor

echo "==> Seeding the demo flags, segment and experiment"
python3 scripts/seed.py --url "http://localhost:${FLAGSMITH_PORT}" --env-file .env.demo

echo "==> Building and starting OpenSmith and the five shops"
docker compose --env-file .env.demo --profile app up -d --build --wait

# shellcheck disable=SC1091
source .env.demo
cat <<EOF

OpenSmith demo is running.

  Flagsmith dashboard   http://localhost:${FLAGSMITH_PORT}   (log in: ${FLAGSMITH_ADMIN_EMAIL} / ${FLAGSMITH_ADMIN_PASSWORD})
  OpenSmith API docs    http://localhost:${OPENSMITH_PORT}/docs   (OFREP endpoints: POST /ofrep/v1/evaluate/flags[/{key}])
  Shop in Node.js       http://localhost:${SHOP_NODE_PORT}/?user=alice&country=IN
  Shop in Python        http://localhost:${SHOP_PYTHON_PORT}/?user=alice&country=IN
  Shop in Go            http://localhost:${SHOP_GO_PORT}/?user=alice&country=IN
  Shop in .NET          http://localhost:${SHOP_DOTNET_PORT}/?user=alice&country=IN
  Shop in the browser   http://localhost:${SHOP_WEB_PORT}/?user=alice&country=IN   (runs in your browser)

Try it:
  curl -s -X POST http://localhost:${OPENSMITH_PORT}/ofrep/v1/evaluate/flags/checkout_cta \\
       -H "Authorization: Bearer ${FLAGSMITH_CLIENT_KEY}" -d '{"context":{"targetingKey":"alice"}}'

  python3 scripts/traffic.py        # 2,000 simulated shoppers, then the A/B result from Flagsmith

Stop with ./demo.sh down
EOF
