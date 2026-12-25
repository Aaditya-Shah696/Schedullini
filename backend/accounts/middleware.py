"""Supabase JWT validation middleware.

Sets `request.auth_user_id` (str UUID or None) and `request.is_demo`. Verification order:
- SUPABASE_JWKS_URL set  -> asymmetric keys via PyJWKClient (cached).
- SUPABASE_JWT_SECRET set -> legacy HS256 shared secret.
- "demo." tokens -> accounts/demo.py (DEMO_MODE only, limited paths).
- DEV_AUTH_BYPASS (DEBUG-only) -> X-Dev-User-Id header.

RLS in Supabase is defense-in-depth; this middleware is the primary boundary.

Sync-and-async-capable (__call__ and __acall__) so a sync middleware here
doesn't force the async SSE view onto a sync adapter thread.
"""

from __future__ import annotations

import logging
import uuid

import jwt
from asgiref.sync import iscoroutinefunction, markcoroutinefunction, sync_to_async
from django.conf import settings

from accounts.demo import TOKEN_PREFIX, verify_demo_token

log = logging.getLogger(__name__)

_jwk_client: jwt.PyJWKClient | None = None


def _get_jwk_client() -> jwt.PyJWKClient:
    global _jwk_client
    if _jwk_client is None:
        _jwk_client = jwt.PyJWKClient(settings.SUPABASE_JWKS_URL, cache_keys=True, lifespan=3600)
    return _jwk_client


def verify_token(token: str) -> str | None:
    """Return the subject (user id) for a valid Supabase JWT, else None."""
    try:
        if settings.SUPABASE_JWKS_URL:
            signing_key = _get_jwk_client().get_signing_key_from_jwt(token).key
            claims = jwt.decode(
                token,
                signing_key,
                algorithms=["RS256", "ES256"],
                audience=settings.SUPABASE_JWT_AUDIENCE,
                options={"require": ["exp", "sub"]},
            )
        elif settings.SUPABASE_JWT_SECRET:
            claims = jwt.decode(
                token,
                settings.SUPABASE_JWT_SECRET,
                algorithms=["HS256"],
                audience=settings.SUPABASE_JWT_AUDIENCE,
                options={"require": ["exp", "sub"]},
            )
        else:
            return None
        return str(claims["sub"])
    except jwt.PyJWTError as e:
        log.debug("JWT rejected: %s", e)
        return None


class SupabaseAuthMiddleware:
    sync_capable = True
    async_capable = True

    def __init__(self, get_response):
        self.get_response = get_response
        # Match get_response's sync/async mode.
        self.async_mode = iscoroutinefunction(get_response)
        if self.async_mode:
            markcoroutinefunction(self)

    def __call__(self, request):
        if self.async_mode:
            return self.__acall__(request)
        request.is_demo = False
        request.auth_user_id = self._authenticate(request)
        return self.get_response(request)

    async def __acall__(self, request):
        request.is_demo = False
        # _authenticate can block on a JWKS fetch; keep it off the event loop.
        request.auth_user_id = await sync_to_async(self._authenticate, thread_sensitive=False)(request)
        return await self.get_response(request)

    def _authenticate(self, request) -> str | None:
        header = request.META.get("HTTP_AUTHORIZATION", "")
        if header.startswith("Bearer "):
            token = header[len("Bearer "):].strip()
            if token.startswith(TOKEN_PREFIX):
                request.is_demo = True
                return verify_demo_token(token, request.path)
            user_id = verify_token(token)
            if user_id:
                return user_id
        if settings.DEV_AUTH_BYPASS:
            dev_user = request.META.get("HTTP_X_DEV_USER_ID", "").strip()
            if dev_user:
                try:
                    return str(uuid.UUID(dev_user))
                except ValueError:
                    return None
        return None
