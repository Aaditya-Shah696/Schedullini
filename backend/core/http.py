"""View plumbing: JSON parsing, pydantic validation, error translation,
auth enforcement, and a small cache-backed rate limiter.

New endpoints are plain Django views (no DRF); this module is the single
place request/response conventions live.
"""

from __future__ import annotations

import functools
import json
import logging
import time
from collections.abc import Callable
from typing import TypeVar

from django.conf import settings
from django.core.cache import cache
from django.http import HttpRequest, JsonResponse
from pydantic import BaseModel, ValidationError

from core.exceptions import (
    MalformedInput,
    NotAuthenticated,
    RateLimited,
    SchedulliniError,
)

log = logging.getLogger(__name__)
M = TypeVar("M", bound=BaseModel)


def parse_body(request: HttpRequest, model: type[M]) -> M:
    try:
        raw = json.loads(request.body or b"{}")
    except json.JSONDecodeError as e:
        raise MalformedInput(f"invalid JSON body: {e}") from e
    try:
        return model.model_validate(raw)
    except ValidationError as e:
        first = e.errors()[0]
        loc = ".".join(str(p) for p in first.get("loc", ()))
        raise MalformedInput(f"{loc}: {first.get('msg', 'invalid')}" if loc else str(first.get("msg"))) from e


def error_response(exc: SchedulliniError) -> JsonResponse:
    return JsonResponse(exc.to_dict(), status=exc.status)


def check_rate_limit(key: str, limit: int, window_seconds: int = 60) -> None:
    """Fixed-window counter in the cache. Raises RateLimited beyond `limit`."""
    bucket = int(time.time() // window_seconds)
    cache_key = f"rl:{key}:{bucket}"
    try:
        added = cache.add(cache_key, 1, timeout=window_seconds + 5)
        count = 1 if added else cache.incr(cache_key)
    except ValueError:  # key expired between add and incr
        cache.add(cache_key, 1, timeout=window_seconds + 5)
        count = 1
    if count > limit:
        raise RateLimited(f"rate limit exceeded ({limit}/min)")


def api_view(methods: list[str], auth_required: bool = True, rate_limit: int | None = None):
    """Decorator for sync JSON views: method check, auth, rate limit,
    typed-exception translation. The wrapped view returns a JsonResponse
    (or any HttpResponse)."""

    def decorator(fn: Callable):
        @functools.wraps(fn)
        def wrapper(request: HttpRequest, *args, **kwargs):
            if request.method == "OPTIONS":  # CORS preflight passthrough
                return JsonResponse({}, status=200)
            if request.method not in methods:
                return JsonResponse({"error": "method_not_allowed"}, status=405)
            try:
                # Rate limit before the auth check, so unauthenticated floods
                # are still throttled. Keyed by IP when there's no identity yet.
                limit = rate_limit or settings.API_RATE_LIMIT_PER_MINUTE
                identity = getattr(request, "auth_user_id", None) or request.META.get("REMOTE_ADDR", "anon")
                check_rate_limit(f"{fn.__name__}:{identity}", limit)
                if auth_required and not getattr(request, "auth_user_id", None):
                    raise NotAuthenticated("authentication required")
                return fn(request, *args, **kwargs)
            except SchedulliniError as e:
                if e.status >= 500:
                    log.exception("api error in %s", fn.__name__)
                return error_response(e)

        wrapper.csrf_exempt = True  # token-auth API; no cookie sessions
        return wrapper

    return decorator
