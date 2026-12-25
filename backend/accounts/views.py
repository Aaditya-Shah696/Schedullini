from __future__ import annotations

from django.conf import settings
from django.http import JsonResponse
from pydantic import BaseModel, Field

from accounts import demo as demo_students
from accounts.services import (
    chat_available,
    completed_list,
    get_or_create_profile,
    profile_dict,
    save_details,
)
from core.exceptions import NotFound
from core.http import api_view, parse_body


class DetailsBody(BaseModel):
    major: str
    start_term: str
    grad_term: str
    max_credits: float
    completed: dict[str, str] = Field(default_factory=dict, max_length=200)  # code -> term
    transcript_id: str = ""


@api_view(["GET", "POST"])
def me(request):
    """GET: the student. POST: save the details form."""
    if request.method == "POST":
        profile = save_details(request.auth_user_id, **parse_body(request, DetailsBody).model_dump())
    else:
        profile = get_or_create_profile(request.auth_user_id)
    return JsonResponse(
        {**profile_dict(profile), "completed": completed_list(profile), "chat_available": chat_available()}
    )


class DemoBody(BaseModel):
    major: str = ""


@api_view(["GET", "POST"], auth_required=False, rate_limit=30)
def demo(request):
    """GET: whether this deployment offers the demo. POST: start one."""
    if request.method == "GET":
        return JsonResponse(
            {"enabled": settings.DEMO_MODE, "majors": demo_students.demo_majors() if settings.DEMO_MODE else []}
        )
    if not settings.DEMO_MODE:
        raise NotFound("the demo is not enabled on this deployment")
    body = parse_body(request, DemoBody)
    profile = demo_students.create_demo_student(body.major)
    return JsonResponse(
        {"token": demo_students.make_token(str(profile.user_id)), "major": profile.major.name}, status=201
    )
