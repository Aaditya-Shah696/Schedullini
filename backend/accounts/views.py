from __future__ import annotations

from django.http import JsonResponse

from accounts.services import get_or_create_profile, profile_dict
from core.http import api_view


@api_view(["GET"])
def me(request):
    profile = get_or_create_profile(request.auth_user_id)
    return JsonResponse(profile_dict(profile))
