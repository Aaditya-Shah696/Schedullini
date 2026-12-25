#!/usr/bin/env bash
# Run Schedullini on this computer:  ./start.sh
#
# The first run installs what it needs into this folder and takes a minute or
# two; later runs take a few seconds. Your plan is saved in backend/db.sqlite3.
#
#   PORT=8001 ./start.sh     use another port
#   NO_OPEN=1 ./start.sh     don't open the browser
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

PORT="${PORT:-8000}"
URL="http://localhost:$PORT"
PY=backend/.venv/bin/python

say() { printf '%s\n' "$*"; }
RETRY="That didn't finish. Check your internet connection and run ./start.sh again."
die() { printf '%s\n' "$*" >&2; exit 1; }

if curl -s -o /dev/null --max-time 2 "http://127.0.0.1:$PORT/"; then
  die "Something is already running at $URL. Open it if that's Schedullini, or use another port: PORT=8001 ./start.sh"
fi

# --- Python packages (again only when requirements.txt changes)
if ! cmp -s backend/requirements.txt backend/.venv/installed.txt; then
  say "Installing Python packages…"
  if command -v uv >/dev/null; then
    [ -x "$PY" ] || uv venv --quiet --python 3.13 backend/.venv
    uv pip install --quiet --python "$PY" -r backend/requirements.txt || die "$RETRY"
  else
    if [ ! -x "$PY" ]; then
      for candidate in python3.13 python3.12 python3.14 python3; do
        if "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 12))' 2>/dev/null; then
          "$candidate" -m venv backend/.venv
          break
        fi
      done
      [ -x "$PY" ] || die "Schedullini needs Python 3.12 or newer: https://www.python.org/downloads/"
    fi
    "$PY" -m pip install --quiet --disable-pip-version-check --timeout 60 -r backend/requirements.txt || die "$RETRY"
  fi
  cp backend/requirements.txt backend/.venv/installed.txt
fi

# --- The web page (again only when its files change). The id is the one local
# user; there is no sign-in.
BUILT=frontend/dist/.local-build
if [ ! -f "$BUILT" ] || [ -n "$(find frontend -path frontend/node_modules -prune -o -path frontend/dist -prune \
     -o -path frontend/cypress -prune -o -type f ! -name '*.tsbuildinfo' -newer "$BUILT" -print)" ]; then
  command -v npm >/dev/null || die "Schedullini needs Node.js 22 or newer: https://nodejs.org"
  say "Building the page…"
  if ! cmp -s frontend/package-lock.json frontend/node_modules/.installed-lock.json; then
    # the end-to-end test browser isn't needed to run the app
    (cd frontend && CYPRESS_INSTALL_BINARY=0 npm ci --silent --no-audit --no-fund) || die "$RETRY"
    cp frontend/package-lock.json frontend/node_modules/.installed-lock.json
  fi
  (cd frontend && VITE_DEV_USER_ID=11111111-1111-4111-8111-111111111111 VITE_SUPABASE_URL='' \
    VITE_SUPABASE_ANON_KEY='' npm run --silent build -- --logLevel error)
  touch "$BUILT"
fi

# --- Settings. Keys and database addresses exported for other projects are
# ignored: an AI key only counts if it's in backend/.env, so nothing is ever
# billed by surprise.
unset GEMINI_API_KEY GOOGLE_API_KEY ANTHROPIC_API_KEY LLM_PROVIDER AGENT_MODEL SENTRY_DSN
unset SUPABASE_URL SUPABASE_JWKS_URL SUPABASE_JWT_SECRET MEDIA_ROOT DJANGO_ALLOWED_HOSTS
export DATABASE_URL="" CACHE_URL="" DJANGO_ENV=dev DJANGO_DEBUG=1 DEV_AUTH_BYPASS=1 DEMO_MODE=1
# The request limit protects public servers; here it would only get in your way.
export API_RATE_LIMIT_PER_MINUTE=100000
# Only real errors reach the terminal.
export LOG_LEVEL=ERROR PYTHONWARNINGS=ignore SPA_DIST_DIR="$PWD/frontend/dist"

cd backend
manage() { .venv/bin/python manage.py "$@"; }
say "Preparing the database…"
manage migrate --noinput --verbosity 0
if ! manage shell -c 'import sys; from catalog.models import Course; sys.exit(not Course.objects.exists())' >/dev/null 2>&1; then
  manage seed_from_legacy >/dev/null
fi
manage load_requirements --all >/dev/null
manage sweep_expired >/dev/null

if [ -z "${NO_OPEN:-}" ]; then
  (
    for _ in $(seq 40); do
      if curl -fs -o /dev/null "http://127.0.0.1:$PORT/healthz"; then
        { command -v open >/dev/null && open "$URL"; } || { command -v xdg-open >/dev/null && xdg-open "$URL"; } || true
        break
      fi
      sleep 0.25
    done
  ) >/dev/null 2>&1 &
fi

say "Schedullini is at $URL (only this computer can reach it). Press Ctrl+C to stop."
exec .venv/bin/python -m uvicorn schedullini.asgi:application --host 127.0.0.1 --port "$PORT" --log-level warning
