"""Plan endpoints: GET /api/plan, POST /api/plan/edits, POST /api/plan/generate,
POST /api/plan/undo, POST /api/plan/what-if, GET /api/plan/progress. Manual board edits go through the SAME PlanService
path as agent tools; the body carries plan_version for optimistic concurrency.
No LLM call happens on drag — validation here is pure Postgres/engine work.
"""

from __future__ import annotations

from django.http import JsonResponse
from pydantic import BaseModel, Field

from accounts.services import get_or_create_profile
from core.http import api_view, parse_body
from core.ops import parse_ops
from planning import services
from planning.engine import degree_status, engine_for
from planning.validator import validate_board
from planning.what_if import Changes, what_if


class EditsBody(BaseModel):
    ops: list[dict] = Field(min_length=1)
    plan_version: int | None = None
    confirm_token: str | None = None


class GenerateBody(BaseModel):
    plan_version: int | None = None
    confirm_token: str | None = None


class UndoBody(BaseModel):
    plan_version: int | None = None
    event_id: int | None = None


@api_view(["GET"])
def plan(request):
    profile = get_or_create_profile(request.auth_user_id)
    active = services.get_active_plan(request.auth_user_id)
    return JsonResponse(services.plan_payload(active, profile))


class WhatIfBody(BaseModel):
    fail: str = Field(default="", max_length=20)
    away: str = Field(default="", max_length=20)
    max_credits: float | None = Field(default=None, ge=6, le=24)


@api_view(["POST"])
def plan_edits(request):
    body = parse_body(request, EditsBody)
    ops = parse_ops(body.ops)
    profile = get_or_create_profile(request.auth_user_id)
    active = services.get_active_plan(request.auth_user_id)
    engine = engine_for(services.requirement_set_for(profile)[0], plan=active, profile=profile)
    result = services.apply_batch(
        request.auth_user_id,
        ops,
        actor="user",
        expected_version=body.plan_version,
        confirm_token=body.confirm_token,
        engine=engine,
        skip_confirm_gate=True,  # a direct board action is its own confirmation
    )
    result["diff"] = services.enrich_diff_cards(result["diff"], engine.catalog)
    return JsonResponse(result)


@api_view(["POST"], rate_limit=20)
def plan_generate(request):
    """Run the solver directly, no LLM. A non-empty board answers 428 with a
    confirmation token first, exactly as it does for the agent."""
    body = parse_body(request, GenerateBody)
    result = services.generate_into_plan(
        request.auth_user_id,
        confirm_token=body.confirm_token,
        actor="user",
        expected_version=body.plan_version,
    )
    generated = result["generated"]
    return JsonResponse(
        {
            "applied": result["applied"],
            "plan_version": result["plan_version"],
            "violations": result["violations"],
            "notes": generated["suggestions"],
            "unplaced": generated["unplaced"],
        }
    )


@api_view(["POST"])
def plan_undo(request):
    body = parse_body(request, UndoBody)
    result = services.undo_last(
        request.auth_user_id, expected_version=body.plan_version, event_id=body.event_id
    )
    return JsonResponse(result)


@api_view(["POST"], rate_limit=60)
def plan_what_if(request):
    """Replan around a setback. Saves nothing; an empty body returns the
    starting plan and the choices for the form."""
    body = parse_body(request, WhatIfBody)
    return JsonResponse(what_if(request.auth_user_id, Changes(**body.model_dump())))


@api_view(["GET"])
def plan_progress(request):
    """Live requirements sidebar: engine coverage + validator verdict."""
    profile = get_or_create_profile(request.auth_user_id)
    active = services.get_active_plan(request.auth_user_id)
    req_set, fallback = services.requirement_set_for(profile)
    engine = engine_for(req_set, plan=active, profile=profile)
    state = services.board_state_for(active, profile)
    coverage = engine.coverage(state.all_taken())
    violations = validate_board(state, engine, check_requirements=False)
    credits = engine.total_taken_credits(state.all_taken())
    payload = {
        "plan_version": active.version,
        "degree_status": degree_status(coverage, credits, engine.req_set.total_credits),
        "total_credits": credits,
        "required_credits": engine.req_set.total_credits,
        "requirements": [p.to_dict() for p in coverage],
        "violations": [v.model_dump() for v in violations],
    }
    if fallback:
        payload["catalog_year_note"] = services.catalog_year_note(profile, req_set, fallback)
    return JsonResponse(payload)
