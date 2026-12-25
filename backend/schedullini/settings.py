"""Django settings. All secrets and deployment values come from the
environment (12-factor)."""

from __future__ import annotations

import os
from pathlib import Path

import dj_database_url
from corsheaders.defaults import default_headers

BASE_DIR = Path(__file__).resolve().parent.parent

# Local dev .env loader; real env vars always win; no-op if missing.
try:
    from dotenv import load_dotenv

    load_dotenv(BASE_DIR / ".env", override=False)
except ModuleNotFoundError:  # python-dotenv optional; env vars still work without it
    pass


def env_str(name: str, default: str) -> str:
    """Blank value (unset or whitespace) falls back to `default`."""
    raw = os.environ.get(name, "").strip()
    return raw if raw else default


def env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    return raw.lower() in {"1", "true", "yes", "on"}


def env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    return int(raw) if raw else default


# --- Core security -----------------------------------------------------------

# DEBUG requires explicit opt-in (DJANGO_DEBUG=1); never set in production.
DEBUG = env_bool("DJANGO_DEBUG", default=False)
# DJANGO_ENV gates prod-only hardening below (DEV_AUTH_BYPASS, SECURE_*);
# a separate signal from DEBUG.
DJANGO_ENV = env_str("DJANGO_ENV", default="dev" if DEBUG else "prod")

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")
if not SECRET_KEY:
    if DEBUG:
        # Dev-only fallback; production must set DJANGO_SECRET_KEY.
        SECRET_KEY = "dev-only-insecure-key-do-not-deploy"
    else:
        raise RuntimeError("DJANGO_SECRET_KEY must be set when DJANGO_DEBUG is off")

ALLOWED_HOSTS = [
    h.strip() for h in os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h.strip()
]

# --- Apps & middleware -------------------------------------------------------

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.staticfiles",
    "corsheaders",
    "catalog",
    "accounts",
    "planning",
    "agentchat",
    "transcripts",
]

MIDDLEWARE = [
    # CORS must precede CommonMiddleware.
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.middleware.common.CommonMiddleware",
    "accounts.middleware.SupabaseAuthMiddleware",
]

ROOT_URLCONF = "schedullini.urls"
ASGI_APPLICATION = "schedullini.asgi.application"
WSGI_APPLICATION = "schedullini.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": False,
        "OPTIONS": {"context_processors": []},
    }
]

# --- Database ----------------------------------------------------------------
# DATABASE_URL selects Postgres; falls back to SQLite for local dev/CI.

DATABASES = {
    "default": dj_database_url.parse(
        env_str("DATABASE_URL", default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}"),
        conn_max_age=env_int("DB_CONN_MAX_AGE", default=60),
    )
}

if DATABASES["default"]["ENGINE"] == "django.db.backends.sqlite3":
    # By default two overlapping requests that both read then write fail with
    # "database is locked". IMMEDIATE makes the second wait its turn, and WAL
    # lets reads carry on meanwhile.
    DATABASES["default"].setdefault("OPTIONS", {}).update(
        transaction_mode="IMMEDIATE",
        timeout=20,
        init_command="PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;",
    )

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- CORS --------------------------------------------------------------------

CORS_ALLOWED_ORIGINS = [
    o.strip()
    for o in os.environ.get("CORS_ALLOWED_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",")
    if o.strip()
]
# Extends the package's default headers; don't replace them (breaks preflight).
CORS_ALLOW_HEADERS = [*default_headers, "x-dev-user-id"]

# --- Static (whitenoise serves the built SPA in the single-container deploy) --

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
WHITENOISE_ROOT = os.environ.get("SPA_DIST_DIR") or None  # frontend dist/ mounted at /
WHITENOISE_INDEX_FILE = True

MEDIA_ROOT = Path(env_str("MEDIA_ROOT", default=str(BASE_DIR / "media")))

# --- Supabase auth -----------------------------------------------------------
# Either a JWKS URL (asymmetric keys) or the legacy HS256 JWT secret.

SUPABASE_URL = os.environ.get("SUPABASE_URL", "")
SUPABASE_JWKS_URL = os.environ.get(
    "SUPABASE_JWKS_URL",
    f"{SUPABASE_URL}/auth/v1/.well-known/jwks.json" if SUPABASE_URL else "",
)
SUPABASE_JWT_SECRET = os.environ.get("SUPABASE_JWT_SECRET", "")
SUPABASE_JWT_AUDIENCE = env_str("SUPABASE_JWT_AUDIENCE", default="authenticated")

# Local-dev-only: requires DEBUG + DJANGO_ENV=dev + explicit opt-in (three
# independent flags) before X-Dev-User-Id is honored.
DEV_AUTH_BYPASS = DEBUG and DJANGO_ENV == "dev" and env_bool("DEV_AUTH_BYPASS", default=False)

# Public no-sign-up demo with sample students (accounts/demo.py). Never opens
# the chat, so it costs nothing in LLM usage.
DEMO_MODE = env_bool("DEMO_MODE", default=False)
DEMO_SESSION_HOURS = env_int("DEMO_SESSION_HOURS", default=24)

# --- Agent -------------------------------------------------------------------

# Server-side choice only (never user-facing). Supported: "gemini", "anthropic".
# Missing key for the selected provider fails loudly.
LLM_PROVIDER = env_str("LLM_PROVIDER", default="gemini")

ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
GEMINI_API_KEY = env_str("GEMINI_API_KEY", default=env_str("GOOGLE_API_KEY", default=""))

AGENT_MODEL = os.environ.get("AGENT_MODEL", "")  # "" -> selected provider's default
AGENT_SIDE_MODEL = os.environ.get("AGENT_SIDE_MODEL", "")  # "" -> provider default side model
AGENT_EFFORT = env_str("AGENT_EFFORT", default="high")
AGENT_MAX_ITERATIONS = env_int("AGENT_MAX_ITERATIONS", default=12)
AGENT_MAX_TOKENS = env_int("AGENT_MAX_TOKENS", default=8192)
AGENT_CONTEXT_EDIT_AFTER_TURNS = env_int("AGENT_CONTEXT_EDIT_AFTER_TURNS", default=30)
# ~100K-token budget (chars/4 estimate) before truncate_history drops the
# oldest complete turns. Provider-neutral: Gemini's only history management;
# layered under Anthropic's context-management beta.
AGENT_HISTORY_MAX_CHARS = env_int("AGENT_HISTORY_MAX_CHARS", default=100_000 * 4)
# A run_active lock older than this is reclaimed as abandoned; also the
# wall-clock cap AgentRunner checks between iterations.
AGENT_TURN_TIMEOUT_SECONDS = env_int("AGENT_TURN_TIMEOUT_SECONDS", default=300)

# Abuse / cost guards
DAILY_TOKEN_BUDGET = env_int("DAILY_TOKEN_BUDGET", default=500000)  # per user per day
CHAT_RATE_LIMIT_PER_MINUTE = env_int("CHAT_RATE_LIMIT_PER_MINUTE", default=10)
API_RATE_LIMIT_PER_MINUTE = env_int("API_RATE_LIMIT_PER_MINUTE", default=120)
# Proxies in front of the app that append to X-Forwarded-For; the rate limiter
# reads the visitor's address from there. Too low lumps visitors together; too
# high lets them fake an address. Prod already assumes a TLS proxy (see below).
TRUSTED_PROXY_COUNT = env_int("TRUSTED_PROXY_COUNT", default=1 if DJANGO_ENV == "prod" else 0)
TOOL_RESULT_MAX_CHARS = env_int("TOOL_RESULT_MAX_CHARS", default=6000)

# --- Misc --------------------------------------------------------------------

USE_TZ = True
TIME_ZONE = "UTC"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    # JSON formatter (core/logging.py); extra={...} fields merge into the output.
    "formatters": {"json": {"()": "core.logging.JsonFormatter"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "json"}},
    "root": {"handlers": ["console"], "level": env_str("LOG_LEVEL", default="INFO")},
    # Django's own console handler would print each of its messages a second time.
    "loggers": {"django": {"handlers": [], "level": env_str("LOG_LEVEL", default="INFO")}},
}

# Rate limits/budgets need a shared cache; LocMemCache is per-process.
# CACHE_URL (redis) preferred; prod without it falls back to a DB cache —
# run `manage.py createcachetable` once first.
CACHE_URL = env_str("CACHE_URL", default="")
if CACHE_URL.startswith(("redis://", "rediss://")):
    CACHES = {
        "default": {
            "BACKEND": "django_redis.cache.RedisCache",
            "LOCATION": CACHE_URL,
            "OPTIONS": {"CLIENT_CLASS": "django_redis.client.DefaultClient"},
        }
    }
elif DJANGO_ENV == "prod":
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.db.DatabaseCache",
            "LOCATION": "django_cache",
            # The default of 300 would evict live rate-limit counters, which
            # are per visitor.
            "OPTIONS": {"MAX_ENTRIES": 10_000},
        }
    }
else:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "NAME": "schedullini",
        }
    }

# --- Production hardening -----------------------------------------------------
# Gated on DJANGO_ENV=prod, not DEBUG.
if DJANGO_ENV == "prod":
    SECURE_SSL_REDIRECT = env_bool("SECURE_SSL_REDIRECT", default=True)
    # Proxy terminates TLS; required or SECURE_SSL_REDIRECT redirect-loops.
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_HSTS_SECONDS = env_int("SECURE_HSTS_SECONDS", default=60 * 60 * 24 * 365)
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_CONTENT_TYPE_NOSNIFF = True
    SECURE_REFERRER_POLICY = "same-origin"
    X_FRAME_OPTIONS = "DENY"

# --- Observability -------------------------------------------------------------
# No-op when unset; set SENTRY_DSN in the deploy environment to enable.
SENTRY_DSN = env_str("SENTRY_DSN", default="")
if SENTRY_DSN:
    import logging as _logging

    import sentry_sdk
    from sentry_sdk.integrations.django import DjangoIntegration
    from sentry_sdk.integrations.logging import LoggingIntegration

    sentry_sdk.init(
        dsn=SENTRY_DSN,
        environment=DJANGO_ENV,
        integrations=[
            DjangoIntegration(),
            # WARNING+ -> Sentry event; INFO+ -> breadcrumb trail (tool_call/turn_end).
            LoggingIntegration(level=_logging.INFO, event_level=_logging.WARNING),
        ],
        traces_sample_rate=env_int("SENTRY_TRACES_SAMPLE_RATE_PCT", default=0) / 100,
        send_default_pii=False,  # student data stays out of error reports
    )
