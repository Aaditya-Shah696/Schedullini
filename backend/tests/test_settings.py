"""settings.py's safe-defaults behavior, exercised via subprocess.

Django settings are cached on first import, so testing different env-var
combinations needs a fresh interpreter per case — this spawns one per case
and prints a JSON blob of the settings under test.

Isolation: the real .env sets DJANGO_DEBUG=1 and DEV_AUTH_BYPASS=1 for local
dev. `load_dotenv(..., override=False)` means an explicit (even
empty-string) env var always wins over .env — so every case here blanks all
vars settings.py reads first, then layers in only what it cares about.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import connection

BASE_ENV_KEYS = [
    "DJANGO_DEBUG",
    "DJANGO_SECRET_KEY",
    "DJANGO_ENV",
    "DEV_AUTH_BYPASS",
    "DJANGO_ALLOWED_HOSTS",
    "SECURE_HSTS_SECONDS",
    "SECURE_SSL_REDIRECT",
    "TRUSTED_PROXY_COUNT",
]

# .env.example lists these with nothing after the "=".
BLANK_IN_EXAMPLE = ["DATABASE_URL", "MEDIA_ROOT", "CACHE_URL", "GEMINI_API_KEY", "AGENT_MODEL", "SPA_DIST_DIR"]

PROBE = """
import django
django.setup()
import json
from django.conf import settings
print(json.dumps({
    "DEBUG": settings.DEBUG,
    "DB_ENGINE": settings.DATABASES["default"]["ENGINE"],
    "MEDIA_ROOT": str(settings.MEDIA_ROOT),
    "GEMINI_API_KEY": settings.GEMINI_API_KEY,
    "DJANGO_ENV": settings.DJANGO_ENV,
    "TRUSTED_PROXY_COUNT": settings.TRUSTED_PROXY_COUNT,
    "DEV_AUTH_BYPASS": settings.DEV_AUTH_BYPASS,
    "CORS_ALLOW_HEADERS": list(settings.CORS_ALLOW_HEADERS),
    "SECURE_SSL_REDIRECT": getattr(settings, "SECURE_SSL_REDIRECT", None),
    "SESSION_COOKIE_SECURE": getattr(settings, "SESSION_COOKIE_SECURE", None),
    "SECURE_HSTS_SECONDS": getattr(settings, "SECURE_HSTS_SECONDS", None),
}))
"""


def run_with_env(overrides: dict[str, str]) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["DJANGO_SETTINGS_MODULE"] = "schedullini.settings"
    for key in BASE_ENV_KEYS:
        env[key] = ""  # blank baseline — never inherit the dev .env's values
    env.update(overrides)
    return subprocess.run(
        [sys.executable, "-c", PROBE],
        cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,  # callers assert on returncode themselves, including expected non-zero exits
    )


def test_debug_defaults_false_with_no_env_configured():
    """DEBUG must default to False no matter what — the only way in is an
    explicit DJANGO_DEBUG=1."""
    result = run_with_env({"DJANGO_SECRET_KEY": "prod-secret"})
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert data["DEBUG"] is False


def test_missing_secret_key_without_debug_fails_loudly():
    result = run_with_env({})  # DEBUG false (blank), no secret key
    assert result.returncode != 0
    assert "DJANGO_SECRET_KEY must be set" in result.stderr


def test_debug_true_falls_back_to_dev_only_key():
    result = run_with_env({"DJANGO_DEBUG": "1"})
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert data["DEBUG"] is True
    assert data["DJANGO_ENV"] == "dev"  # inferred from DEBUG when unset


def test_dev_auth_bypass_requires_all_three_flags():
    # DEBUG + the flag alone, DJANGO_ENV unset -> infers "dev" from DEBUG=1 -> allowed.
    result = run_with_env({"DJANGO_DEBUG": "1", "DEV_AUTH_BYPASS": "1"})
    data = json.loads(result.stdout)
    assert data["DEV_AUTH_BYPASS"] is True


def test_dev_auth_bypass_blocked_when_django_env_is_prod():
    """DJANGO_ENV=prod (e.g. a misconfigured deploy that also left
    DJANGO_DEBUG=1 set) must still block dev-auth bypass."""
    result = run_with_env({"DJANGO_DEBUG": "1", "DEV_AUTH_BYPASS": "1", "DJANGO_ENV": "prod"})
    data = json.loads(result.stdout)
    assert data["DEV_AUTH_BYPASS"] is False


def test_dev_auth_bypass_blocked_without_the_debug_flag():
    result = run_with_env({"DJANGO_SECRET_KEY": "prod-secret", "DEV_AUTH_BYPASS": "1", "DJANGO_ENV": "dev"})
    data = json.loads(result.stdout)
    assert data["DEBUG"] is False
    assert data["DEV_AUTH_BYPASS"] is False


def test_cors_allow_headers_extends_defaults_not_replaces_them():
    result = run_with_env({"DJANGO_DEBUG": "1"})
    data = json.loads(result.stdout)
    headers = data["CORS_ALLOW_HEADERS"]
    assert "x-dev-user-id" in headers
    assert "authorization" in headers  # a package default — must survive
    assert "content-type" in headers


def test_secure_settings_off_outside_prod():
    result = run_with_env({"DJANGO_DEBUG": "1"})  # DJANGO_ENV infers "dev"
    data = json.loads(result.stdout)
    # falls back to Django's own global default; never set outside DJANGO_ENV=prod
    assert data["SECURE_SSL_REDIRECT"] is False
    assert data["SESSION_COOKIE_SECURE"] is None or data["SESSION_COOKIE_SECURE"] is False


def test_secure_settings_on_in_prod():
    result = run_with_env({"DJANGO_SECRET_KEY": "prod-secret", "DJANGO_ENV": "prod"})
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert data["SECURE_SSL_REDIRECT"] is True
    assert data["SESSION_COOKIE_SECURE"] is True
    assert data["SECURE_HSTS_SECONDS"] == 60 * 60 * 24 * 365


def test_secure_hsts_seconds_is_overridable():
    result = run_with_env(
        {"DJANGO_SECRET_KEY": "prod-secret", "DJANGO_ENV": "prod", "SECURE_HSTS_SECONDS": "3600"}
    )
    data = json.loads(result.stdout)
    assert data["SECURE_HSTS_SECONDS"] == 3600


def test_one_proxy_is_trusted_in_prod_and_none_in_dev():
    def count(**env):
        return json.loads(run_with_env({"DJANGO_SECRET_KEY": "k", **env}).stdout)["TRUSTED_PROXY_COUNT"]

    assert count() == 1
    assert count(DJANGO_DEBUG="1") == 0
    assert count(TRUSTED_PROXY_COUNT="2") == 2


@pytest.mark.django_db(transaction=True)
def test_sqlite_transactions_that_read_then_write_can_overlap(tmp_path):
    """Two visitors at once used to get "database is locked"."""
    from django.conf import settings
    from django.db.backends.sqlite3.base import DatabaseWrapper

    if connection.vendor != "sqlite":
        pytest.skip("SQLite only")
    config = {**connection.settings_dict, "NAME": str(tmp_path / "t.sqlite3"), "OPTIONS": settings.DATABASES["default"]["OPTIONS"]}
    setup = DatabaseWrapper(config, "setup")
    with setup.cursor() as cur:
        cur.execute("CREATE TABLE t (n INTEGER)")
    setup.close()

    def visit(_):
        db = DatabaseWrapper(config, "visit")
        try:
            with db.cursor() as cur:
                cur.execute("BEGIN IMMEDIATE" if db.transaction_mode == "IMMEDIATE" else "BEGIN")
                cur.execute("SELECT count(*) FROM t")
                time.sleep(0.02)
                cur.execute("INSERT INTO t VALUES (1)")
                cur.execute("COMMIT")
        finally:
            db.close()

    with ThreadPoolExecutor(5) as pool:
        list(pool.map(visit, range(10)))


def test_blank_lines_from_env_example_mean_the_defaults():
    result = run_with_env({"DJANGO_DEBUG": "1", "GOOGLE_API_KEY": "g", **dict.fromkeys(BLANK_IN_EXAMPLE, "")})
    assert result.returncode == 0, result.stderr
    values = json.loads(result.stdout)
    assert values["DB_ENGINE"].endswith("sqlite3")
    assert values["MEDIA_ROOT"].endswith("/media")
    assert values["GEMINI_API_KEY"] == "g"
