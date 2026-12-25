import time
import uuid
from typing import ClassVar

import jwt
import pytest
from django.test import override_settings

from accounts.middleware import verify_token

SECRET = "test-jwt-secret"


def mint(sub=None, exp_offset=3600, aud="authenticated", secret=SECRET):
    return jwt.encode(
        {"sub": sub or str(uuid.uuid4()), "aud": aud, "exp": int(time.time()) + exp_offset},
        secret,
        algorithm="HS256",
    )


@override_settings(SUPABASE_JWT_SECRET=SECRET, SUPABASE_JWKS_URL="")
def test_valid_hs256_token():
    user = str(uuid.uuid4())
    assert verify_token(mint(sub=user)) == user


@override_settings(SUPABASE_JWT_SECRET=SECRET, SUPABASE_JWKS_URL="")
@pytest.mark.parametrize(
    "token",
    [
        mint(exp_offset=-100),  # expired
        mint(aud="wrong-audience"),
        mint(secret="other-secret"),
        "garbage.token.here",
    ],
)
def test_invalid_tokens_rejected(token):
    assert verify_token(token) is None


@override_settings(SUPABASE_JWT_SECRET="", SUPABASE_JWKS_URL="")
def test_no_auth_backend_configured_rejects_everything():
    assert verify_token(mint()) is None


@pytest.mark.django_db
def test_dev_bypass_header(client, settings):
    settings.DEV_AUTH_BYPASS = True
    user = str(uuid.uuid4())
    response = client.get("/api/me", HTTP_X_DEV_USER_ID=user)
    assert response.status_code == 200
    assert response.json()["user_id"] == user


@pytest.mark.django_db
def test_dev_bypass_off_means_401(client, settings):
    settings.DEV_AUTH_BYPASS = False
    response = client.get("/api/me", HTTP_X_DEV_USER_ID=str(uuid.uuid4()))
    assert response.status_code == 401


@pytest.mark.django_db
def test_bearer_token_end_to_end(client, settings):
    settings.SUPABASE_JWT_SECRET = SECRET
    settings.SUPABASE_JWKS_URL = ""
    settings.DEV_AUTH_BYPASS = False
    user = str(uuid.uuid4())
    response = client.get("/api/me", HTTP_AUTHORIZATION=f"Bearer {mint(sub=user)}")
    assert response.status_code == 200
    assert response.json()["user_id"] == user


# --- async-capable middleware -----------------------------------------


def test_middleware_declares_async_capable():
    from accounts.middleware import SupabaseAuthMiddleware

    assert SupabaseAuthMiddleware.sync_capable is True
    assert SupabaseAuthMiddleware.async_capable is True


def test_middleware_dispatches_via_acall_for_an_async_chain(settings):
    """Async downstream chain: middleware exposes async __call__ and routes
    through __acall__, authenticating via sync_to_async."""
    import asyncio

    from asgiref.sync import iscoroutinefunction

    from accounts.middleware import SupabaseAuthMiddleware

    settings.DEV_AUTH_BYPASS = True
    seen = {}

    async def async_get_response(request):
        seen["auth_user_id"] = request.auth_user_id
        return "ok"

    mw = SupabaseAuthMiddleware(async_get_response)
    assert mw.async_mode is True
    assert iscoroutinefunction(mw)  # Django's dispatcher checks this

    class FakeRequest:
        META: ClassVar[dict] = {"HTTP_X_DEV_USER_ID": str(uuid.uuid4())}

    request = FakeRequest()
    result = asyncio.run(mw(request))
    assert result == "ok"
    assert seen["auth_user_id"] == request.META["HTTP_X_DEV_USER_ID"]


@pytest.mark.django_db(transaction=True)  # the view writes from another thread
def test_dev_bypass_header_via_async_client(settings):
    """The middleware's async path (__acall__) works end-to-end through
    Django's actual ASGI handler + middleware stack, not just in isolation."""
    import asyncio

    from django.test import AsyncClient

    settings.DEV_AUTH_BYPASS = True
    user = str(uuid.uuid4())

    async def main():
        client = AsyncClient()
        # AsyncClient (ASGI) doesn't translate "HTTP_X_..." kwargs to "X-..."
        # headers like sync Client does; use headers= instead.
        return await client.get("/api/me", headers={"X-Dev-User-Id": user})

    response = asyncio.run(main())
    assert response.status_code == 200
    assert response.json()["user_id"] == user
