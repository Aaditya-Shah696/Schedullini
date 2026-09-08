"""Chat API.

POST /api/chat/threads              -> create a thread
GET  /api/chat/threads              -> list threads
GET  /api/chat/threads/<id>         -> resume (transcript replay)
POST /api/chat/threads/<id>/messages -> user turn, streamed back as SSE

The messages endpoint is the one async view: it runs the sync tool runner
in a worker thread and drains an EventBridge into the StreamingHttpResponse.
A dropped stream cancels the turn between iterations; the client reconciles
via GET /api/plan.
"""

from __future__ import annotations

import asyncio
import json
import uuid as uuid_mod

from asgiref.sync import sync_to_async
from django.conf import settings
from django.db import transaction
from django.http import JsonResponse, StreamingHttpResponse
from django.utils import timezone
from pydantic import BaseModel, Field
from typing import Optional

from accounts.services import check_daily_budget, get_or_create_profile
from agentchat.bridge import EventBridge, acquire_turn_slot, release_turn_slot, run_in_worker
from agentchat.models import ChatThread
from agentchat.runner import AgentRunner
from core.exceptions import (
    NotAuthenticated,
    NotFound,
    RateLimited,
    RunAlreadyActive,
    SchedulliniError,
)
from core.http import api_view, check_rate_limit, error_response
from planning import services as plan_services
from planning.models import PlanEvent


class MessageBody(BaseModel):
    text: str = Field(min_length=1, max_length=8000)
    confirm: Optional[dict] = None  # {"token": "...", "accept": true|false}


@api_view(["POST", "GET"])
def threads(request):
    get_or_create_profile(request.auth_user_id)
    if request.method == "GET":
        rows = ChatThread.objects.filter(user_id=request.auth_user_id)[:50]
        return JsonResponse(
            {
                "threads": [
                    {"id": str(t.id), "title": t.title or "New conversation", "updated_at": t.updated_at.isoformat()}
                    for t in rows
                ]
            }
        )
    plan = plan_services.get_active_plan(request.auth_user_id)
    thread = ChatThread.objects.create(user_id=request.auth_user_id, plan=plan)
    return JsonResponse({"id": str(thread.id), "title": ""}, status=201)


@api_view(["GET"])
def thread_detail(request, thread_id: str):
    """Also returns `events` (diff cards) so the frontend can rebuild them
    on resume, not just replay text."""
    thread = _get_thread(request.auth_user_id, thread_id)
    messages = []
    turn_ids: set[str] = set()
    for m in thread.messages.all():
        if m.role == "user" and m.display_text:
            messages.append({"role": "user", "text": m.display_text, "turn_id": m.turn_id})
        elif m.role == "assistant" and m.display_text:
            messages.append({"role": "assistant", "text": m.display_text, "turn_id": m.turn_id})
        if m.turn_id:
            turn_ids.add(m.turn_id)

    events = []
    if thread.plan_id and turn_ids:
        # actor="system" rows are undo bookkeeping — excluded to avoid double-render.
        qs = PlanEvent.objects.filter(plan_id=thread.plan_id, turn_id__in=turn_ids, actor__in=["agent", "user"])
        for e in qs.order_by("plan_version"):
            events.append(
                {
                    "turn_id": e.turn_id,
                    "event_id": e.pk,
                    "ops": e.ops,
                    "plan_version": e.plan_version,
                    "undone": e.undone,
                    "progress_delta": e.progress_delta,
                }
            )

    return JsonResponse(
        {
            "id": str(thread.id),
            "title": thread.title,
            "run_active": thread.run_active,
            "messages": messages,
            "events": events,
            "usage": {
                "tokens_in": thread.tokens_in, "tokens_out": thread.tokens_out,
                "cost_millicents": thread.cost_millicents,
            },
        }
    )


def _get_thread(user_id: str, thread_id: str) -> ChatThread:
    try:
        thread = ChatThread.objects.get(id=uuid_mod.UUID(thread_id), user_id=user_id)
    except (ChatThread.DoesNotExist, ValueError):
        raise NotFound("thread not found")
    return thread


def _prepare_turn(user_id: str, thread_id: str, body: MessageBody) -> tuple[ChatThread, str]:
    """Sync pre-flight: auth'd thread, budget, rate limit, run serialization."""
    check_rate_limit(f"chat:{user_id}", settings.CHAT_RATE_LIMIT_PER_MINUTE)
    thread = _get_thread(user_id, thread_id)
    check_daily_budget(user_id)
    with transaction.atomic():
        locked = ChatThread.objects.select_for_update().get(pk=thread.pk)
        stale = (
            locked.run_active
            and locked.run_started_at is not None
            and (timezone.now() - locked.run_started_at).total_seconds() > settings.AGENT_TURN_TIMEOUT_SECONDS
        )
        if locked.run_active and not stale:
            raise RunAlreadyActive("a turn is already streaming on this thread")
        locked.run_active = True
        locked.run_started_at = timezone.now()
        locked.save(update_fields=["run_active", "run_started_at"])

    text = body.text.strip()
    if body.confirm and body.confirm.get("token"):
        verb = "accepted" if body.confirm.get("accept") else "rejected"
        token_part = f' confirm_token="{body.confirm["token"]}"' if body.confirm.get("accept") else ""
        text = f'<ui_action>The user {verb} the staged change.{token_part}</ui_action>\n{text}'
    return thread, text


async def thread_messages(request, thread_id: str):
    """POST -> SSE stream of the agent turn."""
    if request.method != "POST":
        return JsonResponse({"error": "method_not_allowed"}, status=405)
    user_id = getattr(request, "auth_user_id", None)
    try:
        if not user_id:
            raise NotAuthenticated("authentication required")
        try:
            body = MessageBody.model_validate(json.loads(request.body or b"{}"))
        except (json.JSONDecodeError, ValueError) as e:
            from core.exceptions import MalformedInput

            raise MalformedInput(f"invalid body: {e}")
        thread, text = await sync_to_async(_prepare_turn)(user_id, thread_id, body)
    except SchedulliniError as e:
        return error_response(e)

    if not acquire_turn_slot():
        await sync_to_async(
            lambda: ChatThread.objects.filter(pk=thread.pk).update(run_active=False)
        )()
        return error_response(RateLimited("server is at capacity; try again in a moment"))

    loop = asyncio.get_running_loop()
    bridge = EventBridge(loop)
    runner = AgentRunner(thread, bridge)
    worker = run_in_worker(bridge, runner.run_turn, text)

    async def event_stream():
        try:
            async for event in bridge.drain():
                if event is None:
                    yield ": ping\n\n"
                    continue
                yield event.encode()
        finally:
            bridge.cancel()  # no-op if the worker already finished
            try:
                await worker
            finally:
                release_turn_slot()

    response = StreamingHttpResponse(event_stream(), content_type="text/event-stream")
    response["Cache-Control"] = "no-cache"
    response["X-Accel-Buffering"] = "no"
    return response


thread_messages.csrf_exempt = True
