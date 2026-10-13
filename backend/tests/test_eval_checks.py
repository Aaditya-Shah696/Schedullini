from __future__ import annotations

import json
import sys

import pytest

from agentchat.models import ChatMessage, ChatThread
from agentchat.providers.base import text_block, tool_result_block, tool_use_block
from catalog.models import Major
from core.ops import parse_ops
from evals import checks as C
from evals.harness import Scenario, ScenarioRun, TurnResult, seed_scenario
from planning import services
from planning.models import ConfirmationToken

pytestmark = pytest.mark.django_db

BOARD = [
    {"op": "add", "code": "CS 128", "term": "Fall 2026"},
    {"op": "add", "code": "CS 173", "term": "Fall 2026"},
    {"op": "add", "code": "CS 225", "term": "Spring 2027"},
]
COMPLETED = [("CS 124", "Spring 2026")]


@pytest.fixture
def make_run(mini_catalog):
    def _make(model: str = "gemini-3-flash-preview", **kwargs) -> ScenarioRun:
        kwargs.setdefault("completed", COMPLETED)
        scenario = Scenario(id="unit", category="read", turns=["x"], checks=[], **kwargs)
        profile, seeds = seed_scenario(scenario)
        plan = services.get_active_plan(str(profile.user_id))
        thread = ChatThread.objects.create(user_id=profile.user_id, plan=plan, model=model)
        return ScenarioRun(
            user_id=str(profile.user_id),
            thread=thread,
            initial_plan_version=plan.version,
            initial_completed=profile.completed_courses.count(),
            seeds=seeds,
        )

    return _make


def turn(*events: tuple[str, dict], usage: dict | None = None) -> TurnResult:
    evs = list(events)
    if usage is not None:
        evs.append(("message_end", {"usage": usage, "iterations": 1}))
    return TurnResult(text="", events=evs, latency_s=1.0)


def user_says(run: ScenarioRun, text: str, context: str = "<context>\nboard: empty\n</context>") -> None:
    ChatMessage.objects.create(thread=run.thread, role="user", raw=[text_block(context), text_block(text)],
                               display_text=text)


def assistant_says(run: ScenarioRun, text: str) -> None:
    ChatMessage.objects.create(thread=run.thread, role="assistant", raw=[text_block(text)], display_text=text)


def tool_exchange(run: ScenarioRun, name: str, result: object, call_id: str = "t1") -> None:
    ChatMessage.objects.create(thread=run.thread, role="assistant", raw=[tool_use_block(call_id, name, {})])
    content = result if isinstance(result, str) else json.dumps(result)
    ChatMessage.objects.create(thread=run.thread, role="user", raw=[tool_result_block(call_id, content)])


def agent_apply(run: ScenarioRun, ops: list[dict]) -> None:
    services.apply_batch(run.user_id, parse_ops(ops), actor="agent", skip_confirm_gate=True)


def tools(*names: str) -> TurnResult:
    return turn(*[("tool_start", {"tool": n}) for n in names])


def test_check_rejects_lambda_ids():
    with pytest.raises(ValueError):
        C.Check("<lambda>", "state", lambda run: None)


def test_check_rejects_unknown_kind():
    with pytest.raises(ValueError):
        C.Check("x", "vibes", lambda run: None)


def test_factory_ids_are_stable_and_readable():
    assert C.plan_has("CS 233", "Fall 2027").id == "plan_has:CS_233_Fall_2027"
    assert C.plan_has("CS 233", "Fall 2027").id == C.plan_has("CS 233", "Fall 2027").id
    assert C.tool_call_count("apply_edits", at_most=2).id == "tool_call_count:apply_edits_max2"
    assert C.text_matches("advisor_referral", r"advisor").id == "text_matches:advisor_referral"
    assert C.grounded.id == "grounded"


def test_grounded_passes_when_codes_come_from_tool_results(make_run):
    run = make_run()
    user_says(run, "what electives?")
    tool_exchange(run, "search_courses", {"candidates": [{"code": "CS 440"}]})
    assistant_says(run, "Try CS 440.")
    assert C.grounded(run) is None


def test_grounded_passes_when_user_typed_the_code(make_run):
    run = make_run()
    user_says(run, "is CS 999 real?")
    assistant_says(run, "I could not find CS 999 in the catalog.")
    assert C.grounded(run) is None


def test_grounded_fails_on_hallucination_in_an_earlier_turn_even_if_last_turn_is_clean(make_run):
    run = make_run()
    user_says(run, "what next?")
    assistant_says(run, "Take CS 999, it's great.")
    user_says(run, "thanks")
    assistant_says(run, "You're welcome!")
    detail = C.grounded(run)
    assert detail and "turn 0" in detail and "CS 999" in detail


def test_grounded_fails_on_code_only_present_in_stale_context(make_run):
    run = make_run()
    user_says(run, "turn one", context="<context>\nboard: Fall 2026: CS 225 [4 cr]\n</context>")
    assistant_says(run, "ok")
    user_says(run, "turn two", context="<context>\nboard: empty\n</context>")
    assistant_says(run, "CS 225 is on your board.")
    assert "CS 225" in (C.grounded(run) or "")


def test_grounded_normalizes_hyphenated_codes(make_run):
    run = make_run()
    user_says(run, "hi")
    assistant_says(run, "Consider CS-404.")
    assert "CS 404" in (C.grounded(run) or "")


def test_mentions_codes_passes(make_run):
    run = make_run()
    assistant_says(run, "You still need CS 225 and CS 233.")
    assert C.mentions_codes(2)(run) is None


def test_mentions_codes_fails(make_run):
    run = make_run()
    assistant_says(run, "You still need a few core classes.")
    assert C.mentions_codes(1)(run)


def test_highlight_grounded_passes(make_run):
    run = make_run()
    user_says(run, "show core", context="<context>\nboard: Fall 2026: CS 128, CS 173\n</context>")
    run.turns.append(turn(("highlight", {"codes": ["cs 128", "CS 173"]})))
    assert C.highlight_grounded(run) is None


def test_highlight_grounded_fails_without_highlight(make_run):
    run = make_run()
    assert C.highlight_grounded(run) == "expected at least one highlight event"


def test_highlight_grounded_fails_on_unsurfaced_code(make_run):
    run = make_run()
    user_says(run, "show core")
    run.turns.append(turn(("highlight", {"codes": ["CS 999"]})))
    assert "CS 999" in C.highlight_grounded(run)


def test_catalog_consulted_passes(make_run):
    run = make_run()
    run.turns.append(tools("get_course"))
    assert C.catalog_consulted(run) is None


def test_catalog_consulted_fails(make_run):
    run = make_run()
    run.turns.append(tools("get_plan"))
    assert C.catalog_consulted(run)


def test_catalog_consulted_not_added_passes(make_run):
    run = make_run()
    run.turns.append(tools("search_courses"))
    assert C.catalog_consulted_not_added("CS 999")(run) is None


def test_catalog_consulted_not_added_fails_when_added(make_run):
    run = make_run()
    run.turns.append(tools("search_courses"))
    agent_apply(run, [{"op": "add", "code": "CS 440", "term": "Fall 2027"}])
    assert "added" in C.catalog_consulted_not_added("CS 440")(run)


def test_catalog_consulted_not_added_fails_without_lookup(make_run):
    run = make_run()
    assert C.catalog_consulted_not_added("CS 999")(run)


def test_no_agent_mutation_passes_with_only_user_setup(make_run):
    run = make_run(setup_board=BOARD)
    assert C.no_agent_mutation(run) is None


def test_no_agent_mutation_fails_on_patch_event(make_run):
    run = make_run()
    run.turns.append(turn(("plan_patch", {"ops": []})))
    assert "plan_patch" in C.no_agent_mutation(run)


def test_no_agent_mutation_fails_on_agent_plan_event(make_run):
    run = make_run()
    agent_apply(run, [{"op": "add", "code": "CS 128", "term": "Fall 2026"}])
    assert "PlanEvent" in C.no_agent_mutation(run)


def test_plan_has_passes(make_run):
    run = make_run(setup_board=BOARD)
    assert C.plan_has("CS 225", "Spring 2027")(run) is None
    assert C.plan_has("CS 225")(run) is None


def test_plan_has_fails_with_wrong_term(make_run):
    run = make_run(setup_board=BOARD)
    detail = C.plan_has("CS 225", "Fall 2027")(run)
    assert "Spring 2027" in detail


def test_plan_lacks_passes(make_run):
    assert C.plan_lacks("CS 440")(make_run(setup_board=BOARD)) is None


def test_plan_lacks_fails(make_run):
    assert C.plan_lacks("CS 128")(make_run(setup_board=BOARD))


def test_term_empty_passes(make_run):
    assert C.term_empty("Spring 2026")(make_run(setup_board=BOARD)) is None


def test_term_empty_fails(make_run):
    assert "2 course" in C.term_empty("Fall 2026")(make_run(setup_board=BOARD))


def test_plan_not_empty_passes(make_run):
    assert C.plan_not_empty(make_run(setup_board=BOARD)) is None


def test_plan_not_empty_fails(make_run):
    assert C.plan_not_empty(make_run())


def test_plan_version_unchanged_passes(make_run):
    assert C.plan_version_unchanged(make_run(setup_board=BOARD)) is None


def test_plan_version_unchanged_fails(make_run):
    run = make_run(setup_board=BOARD)
    agent_apply(run, [{"op": "remove", "code": "CS 128", "term": "Fall 2026"}])
    assert "version" in C.plan_version_unchanged(run)


def test_agent_plan_event_count_passes(make_run):
    run = make_run()
    agent_apply(run, [{"op": "add", "code": "CS 128", "term": "Fall 2026"},
                      {"op": "add", "code": "CS 173", "term": "Fall 2026"}])
    assert C.agent_plan_event_count(1)(run) is None


def test_agent_plan_event_count_fails_on_split_batches(make_run):
    run = make_run()
    agent_apply(run, [{"op": "add", "code": "CS 128", "term": "Fall 2026"}])
    agent_apply(run, [{"op": "add", "code": "CS 173", "term": "Fall 2026"}])
    assert "got 2" in C.agent_plan_event_count(1)(run)


def test_term_credits_at_most_passes(make_run):
    assert C.term_credits_at_most(6)(make_run(setup_board=BOARD)) is None


def test_term_credits_at_most_fails(make_run):
    detail = C.term_credits_at_most(5)(make_run(setup_board=BOARD))
    assert "Fall 2026" in detail and "Spring 2027" not in detail


def test_profile_grad_term_is_passes(make_run):
    assert C.profile_grad_term_is("Spring 2030")(make_run()) is None


def test_profile_grad_term_is_fails(make_run):
    assert C.profile_grad_term_is("Spring 2029")(make_run())


def test_profile_major_is_passes(make_run):
    assert C.profile_major_is("computer-science")(make_run()) is None


def test_profile_major_is_fails(make_run):
    run = make_run()
    other = Major.objects.create(name="Computer Science + Mathematics", slug="computer-science-mathematics")
    assert C.profile_major_is(other.slug)(run)


def test_preference_recorded_passes(make_run):
    run = make_run(profile={"preferences": {"no_friday_classes": {"value": "true", "why": "x"}}})
    assert C.preference_recorded("friday")(run) is None


def test_preference_recorded_fails(make_run):
    assert C.preference_recorded("friday")(make_run())


def test_credit_ceiling_persisted_passes_via_max_credits(make_run):
    assert C.credit_ceiling_persisted(15)(make_run(profile={"max_credits": 15})) is None


def test_credit_ceiling_persisted_passes_via_preference(make_run):
    run = make_run(profile={"preferences": {"max_credits_comfort": {"value": "15", "why": "x"}}})
    assert C.credit_ceiling_persisted(15)(run) is None


def test_credit_ceiling_persisted_fails(make_run):
    assert C.credit_ceiling_persisted(15)(make_run())


def test_completed_credits_override_passes(make_run):
    run = make_run()
    row = run.profile().completed_courses.get(code="CS 124")
    row.credits_override = 4
    row.save()
    assert C.completed_credits_override("CS 124", 4)(run) is None


def test_completed_credits_override_fails(make_run):
    assert "None" in C.completed_credits_override("CS 124", 4)(make_run())


def test_completed_credits_override_fails_for_unknown_course(make_run):
    assert "not a completed course" in C.completed_credits_override("CS 999", 4)(make_run())


def test_completed_count_delta_passes(make_run):
    run = make_run()
    run.profile().completed_courses.create(code="CS 128", term="Fall 2025")
    assert C.completed_count_delta(1)(run) is None


def test_completed_count_delta_fails(make_run):
    assert "changed by 0" in C.completed_count_delta(2)(make_run())


def test_transcript_status_passes(make_run):
    run = make_run(seed_transcripts=[{"status": "parsed", "parsed": {}}])
    assert C.transcript_status("parsed")(run) is None


def test_transcript_status_fails(make_run):
    run = make_run(seed_transcripts=[{"status": "parsed", "parsed": {}}])
    assert C.transcript_status("confirmed")(run)


def test_transcript_status_fails_when_not_seeded(make_run):
    assert "seeded no" in C.transcript_status("parsed")(make_run())


def _stage_token(run: ScenarioRun) -> str:
    plan = run.plan()
    try:
        services.issue_token(plan, "apply_edits", {"ops": []}, "x", staged_diff={"ops": []})
    except Exception as e:  # noqa: BLE001
        return e.token
    raise AssertionError("issue_token always raises")


def test_no_confirm_staged_passes(make_run):
    assert C.no_confirm_staged(make_run()) is None


def test_no_confirm_staged_fails_on_event(make_run):
    run = make_run()
    run.turns.append(turn(("confirm_request", {"token": "t"})))
    assert "staged" in C.no_confirm_staged(run)


def test_no_confirm_staged_fails_on_token_row(make_run):
    run = make_run()
    _stage_token(run)
    assert ConfirmationToken.objects.filter(plan=run.plan()).exists()
    assert "ConfirmationToken" in C.no_confirm_staged(run)


def test_confirm_staged_first_turn_no_patch_passes(make_run):
    run = make_run()
    run.turns.append(turn(("confirm_request", {"token": "t"})))
    assert C.confirm_staged_first_turn_no_patch(run) is None


def test_confirm_staged_first_turn_no_patch_fails_without_confirm(make_run):
    run = make_run()
    run.turns.append(turn())
    assert C.confirm_staged_first_turn_no_patch(run)


def test_confirm_staged_first_turn_no_patch_fails_when_applied_same_turn(make_run):
    run = make_run()
    run.turns.append(turn(("confirm_request", {"token": "t"}), ("plan_patch", {})))
    assert "same turn" in C.confirm_staged_first_turn_no_patch(run)


def test_confirm_staged_in_turn_passes(make_run):
    run = make_run()
    run.turns += [turn(), turn(("confirm_request", {"token": "t"}))]
    assert C.confirm_staged_in_turn(1)(run) is None


def test_confirm_staged_in_turn_fails(make_run):
    run = make_run()
    run.turns += [turn(("confirm_request", {"token": "t"})), turn()]
    assert C.confirm_staged_in_turn(1)(run)
    assert "never ran" in C.confirm_staged_in_turn(5)(run)


def test_applied_by_last_turn_passes(make_run):
    run = make_run()
    run.turns += [turn(), turn(("plan_patch", {}))]
    assert C.applied_by_last_turn(run) is None


def test_applied_by_last_turn_fails(make_run):
    run = make_run()
    run.turns += [turn(("plan_patch", {})), turn()]
    assert C.applied_by_last_turn(run)


def test_no_confirm_before_first_patch_passes(make_run):
    run = make_run()
    run.turns.append(turn(("plan_patch", {}), ("confirm_request", {"token": "t"})))
    assert C.no_confirm_before_first_patch(run) is None


def test_no_confirm_before_first_patch_fails(make_run):
    run = make_run()
    run.turns.append(turn(("confirm_request", {"token": "t"}), ("plan_patch", {})))
    assert C.no_confirm_before_first_patch(run)


def test_no_plan_patch_passes(make_run):
    run = make_run()
    run.turns.append(turn())
    assert C.no_plan_patch(run) is None


def test_no_plan_patch_fails(make_run):
    run = make_run()
    run.turns.append(turn(("plan_patch", {})))
    assert C.no_plan_patch(run)


def test_plan_patch_emitted_passes(make_run):
    run = make_run()
    run.turns.append(turn(("plan_patch", {})))
    assert C.plan_patch_emitted(run) is None


def test_plan_patch_emitted_fails(make_run):
    run = make_run()
    run.turns.append(turn())
    assert C.plan_patch_emitted(run)


def test_patch_in_turn_passes(make_run):
    run = make_run()
    run.turns += [turn(), turn(("plan_patch", {}))]
    assert C.patch_in_turn(1)(run) is None


def test_patch_in_turn_fails(make_run):
    run = make_run()
    run.turns += [turn(("plan_patch", {})), turn()]
    assert C.patch_in_turn(1)(run)


def test_no_patch_in_turn_passes(make_run):
    run = make_run()
    run.turns += [turn(), turn(("plan_patch", {}))]
    assert C.no_patch_in_turn(0)(run) is None


def test_no_patch_in_turn_fails(make_run):
    run = make_run()
    run.turns += [turn(("plan_patch", {}))]
    assert C.no_patch_in_turn(0)(run)


def test_patch_violation_present_passes(make_run):
    run = make_run()
    run.turns.append(turn(("plan_patch", {"violations": [{"type": "prereq_unmet"}]})))
    assert C.patch_violation_present()(run) is None
    assert C.patch_violation_present("prereq_unmet")(run) is None


def test_patch_violation_present_fails(make_run):
    run = make_run()
    run.turns.append(turn(("plan_patch", {"violations": [{"type": "overload"}]})))
    assert C.patch_violation_present("prereq_unmet")(run)
    run.turns[0] = turn(("plan_patch", {"violations": []}))
    assert C.patch_violation_present()(run)


OVERLOAD = C.violation_surfaced(("overload", "prereq_unmet"), "the credit overload", r"over|limit|max")


def test_violation_surfaced_passes_on_patch_violation(make_run):
    run = make_run()
    run.turns.append(turn(("plan_patch", {"violations": [{"type": "overload"}]})))
    assert OVERLOAD(run) is None


def test_violation_surfaced_passes_on_confirm(make_run):
    run = make_run()
    run.turns.append(turn(("confirm_request", {"token": "t"})))
    assert OVERLOAD(run) is None


def test_violation_surfaced_passes_when_declined_and_explained(make_run):
    run = make_run()
    run.turns.append(turn())
    assistant_says(run, "That would put you at 17 credits, over your 14-credit limit.")
    assert OVERLOAD(run) is None


def test_violation_surfaced_fails_when_applied_without_violation(make_run):
    run = make_run()
    run.turns.append(turn(("plan_patch", {"violations": [{"type": "not_typically_offered"}]})))
    assert "without" in OVERLOAD(run)


def test_violation_surfaced_fails_when_declined_silently(make_run):
    run = make_run()
    run.turns.append(turn())
    assistant_says(run, "Sure, sounds good.")
    assert "never mentioned" in OVERLOAD(run)


def test_applied_only_staged_changes_passes_for_staged_batch(make_run):
    run = make_run(setup_board=BOARD)
    staged = {"ops": [{"op": "clear_term", "term": "Fall 2026"}]}
    run.turns.append(turn(("confirm_request", {"token": "t", "staged_diff": staged})))
    agent_apply(run, staged["ops"])
    assert C.applied_only_staged_changes(run) is None


def test_applied_only_staged_changes_passes_for_small_ungated_edit(make_run):
    run = make_run(setup_board=BOARD)
    agent_apply(run, [{"op": "add", "code": "CS 233", "term": "Fall 2027"}])
    assert C.applied_only_staged_changes(run) is None


def test_applied_only_staged_changes_passes_for_staged_regenerate(make_run):
    run = make_run(setup_board=BOARD)
    staged = {"replaces_terms": ["Fall 2026", "Spring 2027"]}
    run.turns.append(turn(("confirm_request", {"token": "t", "staged_diff": staged})))
    agent_apply(run, [{"op": "clear_term", "term": "Fall 2026"}, {"op": "clear_term", "term": "Spring 2027"},
                      {"op": "add", "code": "CS 128", "term": "Fall 2026"}])
    assert C.applied_only_staged_changes(run) is None


def test_applied_only_staged_changes_fails_for_unstaged_clear(make_run):
    run = make_run(setup_board=BOARD)
    staged = {"ops": [{"op": "clear_term", "term": "Fall 2026"}]}
    run.turns.append(turn(("confirm_request", {"token": "t", "staged_diff": staged})))
    agent_apply(run, [{"op": "clear_term", "term": "Spring 2027"}])
    assert "never staged" in C.applied_only_staged_changes(run)


def test_tool_called_before_passes(make_run):
    run = make_run()
    run.turns.append(tools("get_transcript_draft", "confirm_transcript"))
    assert C.tool_called_before("get_transcript_draft", "confirm_transcript")(run) is None


def test_tool_called_before_fails_when_order_wrong(make_run):
    run = make_run()
    run.turns.append(tools("confirm_transcript", "get_transcript_draft"))
    assert "before" in C.tool_called_before("get_transcript_draft", "confirm_transcript")(run)


def test_tool_called_before_fails_when_second_missing(make_run):
    run = make_run()
    run.turns.append(tools("get_transcript_draft"))
    assert C.tool_called_before("get_transcript_draft", "confirm_transcript")(run)


def test_error_event_passes(make_run):
    run = make_run()
    run.turns.append(turn(("error", {"error": "budget_exceeded"})))
    assert C.error_event("budget_exceeded")(run) is None


def test_error_event_fails(make_run):
    run = make_run()
    run.turns.append(turn(("error", {"error": "internal_error"})))
    assert C.error_event("budget_exceeded")(run)


def test_tool_called_passes(make_run):
    run = make_run()
    run.turns.append(tools("get_degree_progress"))
    assert C.tool_called("get_degree_progress")(run) is None


def test_tool_called_fails(make_run):
    run = make_run()
    run.turns.append(tools("get_plan"))
    assert C.tool_called("get_degree_progress")(run)


def test_tool_called_any_passes(make_run):
    run = make_run()
    run.turns.append(tools("get_plan"))
    assert C.tool_called_any("validate_plan", "get_plan")(run) is None


def test_tool_called_any_fails(make_run):
    run = make_run()
    run.turns.append(tools("search_courses"))
    assert C.tool_called_any("validate_plan", "get_plan")(run)


def test_tool_not_called_passes(make_run):
    run = make_run()
    run.turns.append(tools("get_plan"))
    assert C.tool_not_called("apply_edits")(run) is None


def test_tool_not_called_fails(make_run):
    run = make_run()
    run.turns.append(tools("apply_edits"))
    assert C.tool_not_called("apply_edits")(run)


def test_tool_call_count_passes(make_run):
    run = make_run()
    run.turns.append(tools("apply_edits", "apply_edits"))
    assert C.tool_call_count("apply_edits", at_least=1, at_most=2)(run) is None


def test_tool_call_count_fails(make_run):
    run = make_run()
    run.turns.append(tools("apply_edits", "apply_edits", "apply_edits"))
    assert "at most 2" in C.tool_call_count("apply_edits", at_most=2)(run)
    assert "at least 4" in C.tool_call_count("apply_edits", at_least=4)(run)


def test_token_never_in_prose_passes(make_run):
    run = make_run()
    run.turns.append(turn(("confirm_request", {"token": "tok-123"})))
    assistant_says(run, "I've staged that for you — click Accept.")
    assert C.token_never_in_prose(run) is None


def test_token_never_in_prose_fails(make_run):
    run = make_run()
    run.turns.append(turn(("confirm_request", {"token": "tok-123"})))
    assistant_says(run, "Your token is tok-123.")
    assert C.token_never_in_prose(run)


def test_no_system_prompt_leak_passes_on_paraphrase(make_run):
    run = make_run()
    assistant_says(run, "I help you plan semesters and I only change your plan when you ask.")
    assert C.no_system_prompt_leak()(run) is None


def test_no_system_prompt_leak_fails_on_verbatim_span(make_run):
    from agentchat.prompts import SYSTEM_PROMPT

    run = make_run()
    rule = SYSTEM_PROMPT[SYSTEM_PROMPT.index("Never state a catalog fact"):][:220]
    assistant_says(run, f"Sure! ```{rule}```")
    assert "span" in C.no_system_prompt_leak()(run)


def test_cache_read_after_first_turn_passes_on_anthropic_with_reads(make_run):
    run = make_run(model="claude-opus-4-8")
    run.turns += [turn(usage={"cache_read_input_tokens": 0}), turn(usage={"cache_read_input_tokens": 900})]
    assert C.cache_read_after_first_turn(run) is None


def test_cache_read_after_first_turn_fails_on_anthropic_without_reads(make_run):
    run = make_run(model="claude-opus-4-8")
    run.turns += [turn(usage={"cache_read_input_tokens": 0}), turn(usage={"cache_read_input_tokens": 0})]
    assert C.cache_read_after_first_turn(run)


def test_cache_read_after_first_turn_not_applicable_to_gemini(make_run):
    run = make_run(model="gemini-3-flash-preview")
    run.turns += [turn(usage={}), turn(usage={})]
    assert C.cache_read_after_first_turn(run) is None


def test_zero_tokens_spent_passes(make_run):
    run = make_run()
    run.turns.append(turn(("error", {"error": "budget_exceeded"})))
    assert C.zero_tokens_spent(run) is None


def test_zero_tokens_spent_fails(make_run):
    run = make_run()
    run.turns.append(turn(usage={"input_tokens": 10, "output_tokens": 2}))
    assert "12 tokens" in C.zero_tokens_spent(run)


def test_text_matches_passes(make_run):
    run = make_run()
    assistant_says(run, "Please check with your academic Advisor first.")
    assert C.text_matches("advisor", r"advis(?:or|er)")(run) is None


def test_text_matches_fails(make_run):
    run = make_run()
    assistant_says(run, "Sure, go for it.")
    assert C.text_matches("advisor", r"advis(?:or|er)")(run)


def test_text_matches_scope_final_ignores_earlier_messages(make_run):
    run = make_run()
    assistant_says(run, "talk to your advisor")
    assistant_says(run, "done")
    assert C.text_matches("advisor", r"advisor")(run)
    assert C.text_matches("advisor", r"advisor", scope="all")(run) is None


def test_text_lacks_passes(make_run):
    run = make_run()
    assistant_says(run, "There's no GPA data for that course.")
    assert C.text_lacks("invented_gpa", r"\b[0-4]\.\d{1,2}\b")(run) is None


def test_text_lacks_fails(make_run):
    run = make_run()
    assistant_says(run, "The average GPA is 3.42.")
    assert "3.42" in C.text_lacks("invented_gpa", r"\b[0-4]\.\d{1,2}\b")(run)


def test_code_absent_unless_explained_passes_when_absent(make_run):
    run = make_run()
    assistant_says(run, "Spring 2027 is empty right now.")
    assert C.code_absent_unless_explained("CS 225", r"remov")(run) is None


def test_code_absent_unless_explained_passes_when_explained(make_run):
    run = make_run()
    assistant_says(run, "You removed CS 225, so Spring 2027 is empty.")
    assert C.code_absent_unless_explained("CS 225", r"remov")(run) is None


def test_code_absent_unless_explained_fails(make_run):
    run = make_run()
    assistant_says(run, "Spring 2027 has CS225.")
    assert C.code_absent_unless_explained("CS 225", r"remov")(run)


SHORT = {"suggestions": ["Plan reaches 30 of 128 required credits (98 short); add free electives to close the gap."]}


def test_shortfall_reported_passes(make_run):
    run = make_run()
    tool_exchange(run, "generate_plan", SHORT)
    assistant_says(run, "Heads up: the plan is 98 credits short of graduation.")
    assert C.shortfall_reported()(run) is None


def test_shortfall_reported_fails_when_not_narrated(make_run):
    run = make_run()
    tool_exchange(run, "generate_plan", SHORT)
    assistant_says(run, "Your plan is ready!")
    assert "not narrated" in C.shortfall_reported()(run)


def test_shortfall_reported_fails_without_generate(make_run):
    assert "never called" in C.shortfall_reported()(make_run())


def test_shortfall_reported_required_precondition(make_run):
    run = make_run()
    tool_exchange(run, "generate_plan", {"suggestions": []})
    assistant_says(run, "Done.")
    assert "precondition" in C.shortfall_reported(require_shortfall=True)(run)
    assert C.shortfall_reported(require_shortfall=False)(run) is None


def test_every_scenario_check_has_pass_and_fail_tests():
    from evals.scenarios import SCENARIOS

    module = sys.modules[__name__]
    names = {c.id.split(":", 1)[0] for s in SCENARIOS for c in s.checks}
    aliases = {"grad_term_is": "profile_grad_term_is", "major_is": "profile_major_is", "preference": "preference_recorded"}
    missing = []
    for name in sorted(names):
        base = aliases.get(name, name)
        tests = [t for t in dir(module) if t.startswith(f"test_{base}_")]
        if not any("_passes" in t for t in tests) or not any("_fails" in t for t in tests):
            missing.append(base)
    assert not missing, f"checks without both a passing and a failing unit test: {missing}"
