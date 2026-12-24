"""/healthz and the single-page app shell.

/healthz — deploy-host liveness/readiness probe.

Not behind api_view: no auth or rate limit for health checks. Lives outside
the api/ prefix (schedullini/urls.py) for a stable load-balancer path.
"""

from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.db import connection
from django.db.utils import Error as DjangoDBError
from django.http import FileResponse, Http404, JsonResponse


def healthz(request):
    checks: dict[str, str] = {}

    try:
        with connection.cursor() as cur:
            cur.execute("SELECT 1")
        checks["db"] = "ok"
    except DjangoDBError as e:
        checks["db"] = f"error: {e}"

    try:
        probe = "healthz-probe"
        cache.set(probe, "1", timeout=5)
        checks["cache"] = "ok" if cache.get(probe) == "1" else "error: read-after-write mismatch"
    except Exception as e:  # noqa: BLE001 - cache backends raise a mix of exception types
        checks["cache"] = f"error: {e}"

    healthy = all(v == "ok" for v in checks.values())
    return JsonResponse({"status": "ok" if healthy else "error", "checks": checks}, status=200 if healthy else 503)


def spa(request):
    """index.html for client-side routes such as /planner. Whitenoise only
    answers "/" and real files, so a refresh or a sign-in link landing on a
    route would otherwise 404. The Vite dev server does this in development."""
    index = Path(settings.WHITENOISE_ROOT or "") / "index.html"
    if not settings.WHITENOISE_ROOT or not index.is_file():
        raise Http404("no built frontend (SPA_DIST_DIR)")
    response = FileResponse(index.open("rb"), content_type="text/html")
    response["Cache-Control"] = "no-cache"  # it names the current hashed assets
    return response
