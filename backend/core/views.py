"""/healthz — deploy-host liveness/readiness probe.

Not behind api_view: no auth or rate limit for health checks. Lives outside
the api/ prefix (schedullini/urls.py) for a stable load-balancer path.
"""

from __future__ import annotations

from django.core.cache import cache
from django.db import connection
from django.db.utils import Error as DjangoDBError
from django.http import JsonResponse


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
