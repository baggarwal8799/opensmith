#!/bin/sh
# Write the browser's settings from environment variables, then serve the static files.
set -eu
cat > /usr/share/nginx/html/config.js <<CONFIG
window.OPENSMITH = { url: "${OPENSMITH_PUBLIC_URL:-http://localhost:8080}", clientKey: "${FLAGSMITH_CLIENT_KEY:-}", pollMs: ${POLL_MS:-3000} };
CONFIG
exec nginx -g 'daemon off;'
