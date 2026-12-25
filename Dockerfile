# Single-container deploy. Build from the repo root:
#   docker build -t schedullini -f Dockerfile .
#
# `--target demo` instead builds the public demo, with its own ready-seeded
# SQLite database; fly.toml uses it.
#
# Stage 1 builds the Vite SPA; stage 2 is a pure-Python image running uvicorn
# on the ASGI app (SSE needs ASGI), with whitenoise serving the built SPA from /.

FROM node:22-slim AS spa
WORKDIR /spa
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
# The SPA reaches the API same-origin in production; Supabase auth config
# comes in as build args when real auth is enabled.
ARG VITE_SUPABASE_URL=""
ARG VITE_SUPABASE_ANON_KEY=""
RUN npm run build

FROM python:3.13-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SPA_DIST_DIR=/app/spa-dist
WORKDIR /app

COPY backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/ ./
COPY --from=spa /spa/dist ${SPA_DIST_DIR}

RUN python manage.py collectstatic --noinput 2>/dev/null || true

EXPOSE 8000
# DJANGO_SECRET_KEY, DATABASE_URL, LLM_PROVIDER (+ GEMINI_API_KEY or
# ANTHROPIC_API_KEY for the selected provider), SUPABASE_* come from the
# runtime environment — never baked into the image.
CMD ["uvicorn", "schedullini.asgi:application", "--host", "0.0.0.0", "--port", "8000"]

# The public demo. Sample students are disposable, so the database is a file in
# the image: a fresh machine starts seeded, with nothing else to run or pay for.
# Run only one machine, since each has its own copy.
FROM base AS demo
ENV DJANGO_ENV=prod \
    DEMO_MODE=1 \
    DATABASE_URL=sqlite:////app/demo.sqlite3
RUN export DJANGO_SECRET_KEY=build-only \
    && python manage.py migrate --noinput \
    && python manage.py createcachetable \
    && python manage.py seed_from_legacy \
    && python manage.py load_requirements --all

# Last, so a plain `docker build` still produces the full app.
FROM base AS app
