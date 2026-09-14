import pytest

from core.exceptions import (
    ConfirmationRequired,
    HardViolation,
    NotFound,
    VersionConflict,
)
from core.ops import parse_ops
from planning import services
from planning.models import PlanEvent

pytestmark = pytest.mark.django_db


def uid(student):
    return str(student[0].user_id)


def test_apply_and_event_log(student):
    result = services.apply_batch(uid(student), parse_ops([{"op": "add", "code": "CS 128", "term": "Fall 2026"}]), actor="user")
    assert result["applied"] and result["plan_version"] == 1
    event = PlanEvent.objects.get(plan=student[1])
    assert event.actor == "user"
    assert event.ops == [{"op": "add", "code": "CS 128", "term": "Fall 2026"}]
    assert event.inverse_ops == [{"op": "remove", "code": "CS 128", "term": "Fall 2026"}]


def test_edit_credits_round_trip_and_undo(student):
    """Apply, verify the override sticks and the engine sees it, then undo
    and verify it's cleared back to the catalog value — not just deleted."""
    from planning.engine import engine_for
    from planning.models import PlanCourse

    user = uid(student)
    services.apply_batch(user, parse_ops([{"op": "add", "code": "CS 128", "term": "Fall 2026"}]), actor="user")

    profile, plan = student
    engine = engine_for(services.requirement_set_for(profile)[0], plan=plan)
    assert engine.catalog.credits_of("CS 128") == 3.0  # catalog default, no override yet

    services.apply_batch(
        user, parse_ops([{"op": "edit_credits", "code": "CS 128", "term": "Fall 2026", "credits": 1.0}]), actor="user"
    )
    assert PlanCourse.objects.get(plan=plan, code="CS 128").credits_override == 1.0
    engine = engine_for(services.requirement_set_for(profile)[0], plan=plan)
    assert engine.catalog.credits_of("CS 128") == 1.0

    services.undo_last(user)
    assert PlanCourse.objects.get(plan=plan, code="CS 128").credits_override is None
    engine = engine_for(services.requirement_set_for(profile)[0], plan=plan)
    assert engine.catalog.credits_of("CS 128") == 3.0


def test_edit_credits_hard_violation_when_course_not_placed_there(student):
    with pytest.raises(HardViolation):
        services.apply_batch(
            uid(student),
            parse_ops([{"op": "edit_credits", "code": "CS 128", "term": "Fall 2026", "credits": 3}]),
            actor="user",
        )


def test_atomicity_one_hard_op_applies_nothing(student):
    with pytest.raises(HardViolation):
        services.apply_batch(
            uid(student),
            parse_ops(
                [
                    {"op": "add", "code": "CS 128", "term": "Fall 2026"},
                    {"op": "add", "code": "XX 999", "term": "Fall 2026"},  # unknown -> hard
                ]
            ),
            actor="agent",
        )
    plan = services.get_active_plan(uid(student))
    assert plan.courses.count() == 0
    assert plan.version == 0
    assert PlanEvent.objects.count() == 0


def test_undo_inversion_property(student):
    """apply(ops); undo() == identity — including clear_term restoration."""
    user = uid(student)
    services.apply_batch(user, parse_ops([{"op": "add", "code": "CS 128", "term": "Fall 2026"}]), actor="user")
    services.apply_batch(user, parse_ops([{"op": "add", "code": "CS 173", "term": "Fall 2026"}]), actor="user")
    before = sorted(services.get_active_plan(user).courses.values_list("code", "term"))

    ops = parse_ops(
        [
            {"op": "move", "code": "CS 128", "from_term": "Fall 2026", "to_term": "Spring 2027"},
            {"op": "clear_term", "term": "Fall 2026"},
        ]
    )
    try:
        services.apply_batch(user, ops, actor="agent")
    except ConfirmationRequired as e:
        services.apply_batch(user, ops, actor="agent", confirm_token=e.token)
    services.undo_last(user)
    after = sorted(services.get_active_plan(user).courses.values_list("code", "term"))
    assert after == before


def test_version_conflict_and_guard(student):
    user = uid(student)
    services.apply_batch(user, parse_ops([{"op": "add", "code": "CS 128", "term": "Fall 2026"}]), actor="user")
    with pytest.raises(VersionConflict):
        services.apply_batch(
            user, parse_ops([{"op": "add", "code": "CS 173", "term": "Fall 2026"}]), actor="user", expected_version=0
        )
    # Correct version applies.
    services.apply_batch(
        user, parse_ops([{"op": "add", "code": "CS 173", "term": "Fall 2026"}]), actor="user", expected_version=1
    )


def test_confirm_gate_thresholds(student):
    user = uid(student)
    # Two-course batch: no gate.
    services.apply_batch(
        user,
        parse_ops(
            [
                {"op": "add", "code": "CS 128", "term": "Fall 2026"},
                {"op": "add", "code": "CS 173", "term": "Fall 2026"},
            ]
        ),
        actor="agent",
    )
    # Three-course batch: gated.
    big = parse_ops(
        [
            {"op": "add", "code": "CS 225", "term": "Spring 2027"},
            {"op": "add", "code": "CS 233", "term": "Spring 2027"},
            {"op": "add", "code": "RHET 105", "term": "Spring 2027"},
        ]
    )
    with pytest.raises(ConfirmationRequired) as excinfo:
        services.apply_batch(user, big, actor="agent")
    token = excinfo.value.token
    result = services.apply_batch(user, big, actor="agent", confirm_token=token)
    assert result["applied"]
    # Token is single-use.
    from core.exceptions import MalformedInput

    with pytest.raises(MalformedInput):
        services.apply_batch(user, big, actor="agent", confirm_token=token)


def test_split_batches_same_turn_are_gated(student):
    """The confirm gate is cumulative per turn_id, not per call — two
    2-course batches in the same turn trip confirmation on the second;
    different turn_ids never accumulate."""
    user = uid(student)
    turn = "turn-abc"
    r1 = services.apply_batch(
        user, parse_ops([{"op": "add", "code": "CS 128", "term": "Fall 2026"}, {"op": "add", "code": "CS 173", "term": "Fall 2026"}]),
        actor="agent", turn_id=turn,
    )
    assert r1["applied"]  # 2 codes, under threshold alone

    with pytest.raises(ConfirmationRequired) as excinfo:
        services.apply_batch(
            user,
            parse_ops([{"op": "add", "code": "RHET 105", "term": "Fall 2026"}, {"op": "add", "code": "PHIL 101", "term": "Fall 2026"}]),
            actor="agent", turn_id=turn,
        )
    # 2 (this batch) + 2 (already touched this turn) = 4 >= CONFIRM_BATCH_SIZE.
    services.apply_batch(
        user,
        parse_ops([{"op": "add", "code": "RHET 105", "term": "Fall 2026"}, {"op": "add", "code": "PHIL 101", "term": "Fall 2026"}]),
        actor="agent", turn_id=turn, confirm_token=excinfo.value.token,
    )

    # A fresh turn does not carry the prior turn's touched codes forward.
    r3 = services.apply_batch(
        user, parse_ops([{"op": "add", "code": "MUS 130", "term": "Spring 2027"}, {"op": "add", "code": "ECON 102", "term": "Spring 2027"}]),
        actor="agent", turn_id="turn-xyz",
    )
    assert r3["applied"]


def test_split_batches_only_accumulate_for_agent_actor_with_a_turn_id(student):
    """A user (manual board) batch, or an agent batch with no turn_id, must
    not accumulate across calls — cumulative gating is specifically an
    agent-turn concept."""
    user = uid(student)
    services.apply_batch(
        user, parse_ops([{"op": "add", "code": "CS 128", "term": "Fall 2026"}, {"op": "add", "code": "CS 173", "term": "Fall 2026"}]),
        actor="user",
    )
    result = services.apply_batch(
        user, parse_ops([{"op": "add", "code": "RHET 105", "term": "Fall 2026"}, {"op": "add", "code": "PHIL 101", "term": "Fall 2026"}]),
        actor="user",
    )
    assert result["applied"]  # user actor never accumulates


def test_manual_edits_skip_gate(student):
    user = uid(student)
    big = parse_ops([{"op": "add", "code": c, "term": "Fall 2026"} for c in ("CS 128", "CS 173", "RHET 105")])
    result = services.apply_batch(user, big, actor="user", skip_confirm_gate=True)
    assert result["applied"]


def test_supplied_token_is_redeemed_even_when_the_batch_skips_the_gate(student):
    """A caller presenting a confirm_token is asserting the user already
    confirmed this; the token must be validated and consumed even when the
    batch itself skips the gate."""
    user = uid(student)
    ops = parse_ops([{"op": "add", "code": c, "term": "Fall 2026"} for c in ("CS 128", "CS 173", "RHET 105")])
    with pytest.raises(ConfirmationRequired) as excinfo:
        services.apply_batch(user, ops, actor="agent")  # issues (doesn't apply) the token
    token_str = excinfo.value.token

    result = services.apply_batch(user, ops, actor="user", skip_confirm_gate=True, confirm_token=token_str)
    assert result["applied"]

    from planning.models import ConfirmationToken

    assert ConfirmationToken.objects.get(token=token_str).used is True


def test_mismatched_token_is_rejected_even_when_the_batch_skips_the_gate(student):
    user = uid(student)
    ops_a = parse_ops([{"op": "add", "code": c, "term": "Fall 2026"} for c in ("CS 128", "CS 173", "RHET 105")])
    with pytest.raises(ConfirmationRequired) as excinfo:
        services.apply_batch(user, ops_a, actor="agent")
    ops_b = parse_ops([{"op": "add", "code": c, "term": "Fall 2026"} for c in ("CS 128", "CS 173", "PHIL 101")])

    from core.exceptions import MalformedInput

    with pytest.raises(MalformedInput):
        services.apply_batch(user, ops_b, actor="user", skip_confirm_gate=True, confirm_token=excinfo.value.token)


def test_token_bound_to_payload(student):
    user = uid(student)
    ops_a = parse_ops([{"op": "add", "code": c, "term": "Fall 2026"} for c in ("CS 128", "CS 173", "RHET 105")])
    with pytest.raises(ConfirmationRequired) as excinfo:
        services.apply_batch(user, ops_a, actor="agent")
    ops_b = parse_ops([{"op": "add", "code": c, "term": "Fall 2026"} for c in ("CS 128", "CS 173", "PHIL 101")])
    from core.exceptions import MalformedInput

    with pytest.raises(MalformedInput):
        services.apply_batch(user, ops_b, actor="agent", confirm_token=excinfo.value.token)


def test_generate_confirm_and_undo(student):
    user = uid(student)
    result = services.generate_into_plan(user)  # empty board -> no gate
    assert result["applied"] and result["plan_version"] >= 1
    version_after_generate = result["plan_version"]

    with pytest.raises(ConfirmationRequired) as excinfo:
        services.generate_into_plan(user)  # non-empty board -> gated
    regen = services.generate_into_plan(user, confirm_token=excinfo.value.token)
    assert regen["plan_version"] > version_after_generate

    undo = services.undo_last(user)
    assert undo["applied"]


def test_undo_empty_raises(student):
    with pytest.raises(NotFound):
        services.undo_last(uid(student))


def test_soft_violations_returned_not_blocking(student):
    result = services.apply_batch(
        uid(student), parse_ops([{"op": "add", "code": "CS 225", "term": "Fall 2026"}]), actor="user"
    )
    types = {v["type"] for v in result["violations"]}
    assert "prereq_unmet" in types  # CS 128/CS 173 not scheduled
    assert result["applied"]


# --- undo is validated and event-targeted -------------------------------


def test_undo_add_then_move_double_undo_returns_to_original(student):
    """Strict reverse-chronological undo (add -> move -> undo -> undo) must
    round-trip cleanly, never 500."""
    user = uid(student)
    services.apply_batch(user, parse_ops([{"op": "add", "code": "CS 225", "term": "Fall 2026"}]), actor="user")
    services.apply_batch(
        user, parse_ops([{"op": "move", "code": "CS 225", "from_term": "Fall 2026", "to_term": "Spring 2027"}]),
        actor="user",
    )
    services.undo_last(user)  # undoes the move
    services.undo_last(user)  # undoes the add
    assert services.get_active_plan(user).courses.count() == 0


def test_undo_move_raises_hard_violation_when_course_relocated_since(student):
    """Simulates a concurrent out-of-band relocation so the newest event's
    inverse names a term the course is no longer in — must be a 422
    HardViolation, never a raw DoesNotExist."""
    user = uid(student)
    services.apply_batch(user, parse_ops([{"op": "add", "code": "CS 128", "term": "Fall 2026"}]), actor="user")
    services.apply_batch(
        user, parse_ops([{"op": "move", "code": "CS 128", "from_term": "Fall 2026", "to_term": "Spring 2027"}]),
        actor="user",
    )
    plan = services.get_active_plan(user)
    plan.courses.filter(code="CS 128", term="Spring 2027").update(term="Fall 2027")
    with pytest.raises(HardViolation) as excinfo:
        services.undo_last(user)
    assert excinfo.value.violations[0]["type"] == "not_in_plan"
    # nothing written: course stays where the concurrent change left it
    assert plan.courses.get(code="CS 128").term == "Fall 2027"


def test_undo_clear_term_raises_hard_violation_when_course_readded_elsewhere(student):
    """Guards against 'undo of clear_term after a re-add' raising
    IntegrityError."""
    from planning.models import PlanCourse

    user = uid(student)
    services.apply_batch(user, parse_ops([{"op": "add", "code": "CS 128", "term": "Fall 2026"}]), actor="user")
    services.apply_batch(
        user, parse_ops([{"op": "clear_term", "term": "Fall 2026"}]), actor="user", skip_confirm_gate=True
    )
    plan = services.get_active_plan(user)
    # CS 128 re-added elsewhere out of band; undo would try to restore it to Fall 2026 too -> duplicate
    PlanCourse.objects.create(plan=plan, code="CS 128", term="Spring 2027", position=0)
    with pytest.raises(HardViolation) as excinfo:
        services.undo_last(user)
    assert excinfo.value.violations[0]["type"] == "duplicate_placement"


def test_undo_move_raises_hard_violation_when_source_term_became_locked(student):
    """'add-then-move-then-undo' conflict: the move's origin term becomes
    locked (a course was completed there) before the move is undone."""
    from accounts.models import CompletedCourse

    profile, _ = student
    user = uid(student)
    services.apply_batch(user, parse_ops([{"op": "add", "code": "CS 128", "term": "Fall 2026"}]), actor="user")
    services.apply_batch(
        user, parse_ops([{"op": "move", "code": "CS 128", "from_term": "Fall 2026", "to_term": "Spring 2027"}]),
        actor="user",
    )
    CompletedCourse.objects.create(profile=profile, code="CS 407", term="Fall 2026", source="manual")
    with pytest.raises(HardViolation) as excinfo:
        services.undo_last(user)
    assert excinfo.value.violations[0]["type"] == "locked_term"


def test_undo_event_id_must_be_the_latest(student):
    user = uid(student)
    r1 = services.apply_batch(user, parse_ops([{"op": "add", "code": "CS 128", "term": "Fall 2026"}]), actor="user")
    r2 = services.apply_batch(user, parse_ops([{"op": "add", "code": "CS 173", "term": "Fall 2026"}]), actor="user")
    with pytest.raises(VersionConflict) as excinfo:
        services.undo_last(user, event_id=r1["event_id"])
    assert excinfo.value.code == "not_latest"
    # The actual latest event_id still works.
    result = services.undo_last(user, event_id=r2["event_id"])
    assert result["applied"]


def test_reorder_op_only_changes_position_never_gated(student):
    """reorder is pure re-sequencing — never confirm-gated even across 3+
    codes — and undo restores the prior order."""
    user = uid(student)
    services.apply_batch(
        user,
        parse_ops(
            [
                {"op": "add", "code": "CS 128", "term": "Fall 2026"},
                {"op": "add", "code": "CS 173", "term": "Fall 2026"},
                {"op": "add", "code": "RHET 105", "term": "Fall 2026"},
            ]
        ),
        actor="user",
        skip_confirm_gate=True,
    )
    plan = services.get_active_plan(user)
    before = list(plan.courses.filter(term="Fall 2026").order_by("position").values_list("code", flat=True))
    result = services.apply_batch(
        user,
        parse_ops([{"op": "reorder", "term": "Fall 2026", "codes": ["RHET 105", "CS 128", "CS 173"]}]),
        actor="user",
    )
    assert result["applied"]  # never gated despite touching 3 codes
    after = list(plan.courses.filter(term="Fall 2026").order_by("position").values_list("code", flat=True))
    assert after == ["RHET 105", "CS 128", "CS 173"]

    services.undo_last(user)
    restored = list(plan.courses.filter(term="Fall 2026").order_by("position").values_list("code", flat=True))
    assert restored == before


def test_reorder_rejects_mismatched_codes(student):
    user = uid(student)
    services.apply_batch(user, parse_ops([{"op": "add", "code": "CS 128", "term": "Fall 2026"}]), actor="user")
    with pytest.raises(HardViolation) as excinfo:
        services.apply_batch(
            user,
            parse_ops([{"op": "reorder", "term": "Fall 2026", "codes": ["CS 128", "CS 999"]}]),
            actor="user",
        )
    assert excinfo.value.violations[0]["type"] == "malformed_op"


def test_progress_delta_on_add(student):
    """apply_batch reports which requirements newly became satisfied."""
    user = uid(student)
    # comp_1 needs 1 course from that category; RHET 105 is the only one
    result = services.apply_batch(user, parse_ops([{"op": "add", "code": "RHET 105", "term": "Fall 2026"}]), actor="user")
    assert "comp_1" in result["progress_delta"]["newly_satisfied"]
    assert result["progress_delta"]["newly_unsatisfied"] == []

    # Removing it again must report the reverse.
    result2 = services.apply_batch(user, parse_ops([{"op": "remove", "code": "RHET 105", "term": "Fall 2026"}]), actor="user")
    assert "comp_1" in result2["progress_delta"]["newly_unsatisfied"]
