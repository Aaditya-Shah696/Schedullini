import pytest

from core.ops import parse_ops
from planning.validator import BoardState, apply_ops_to_state, validate_board

pytestmark = pytest.mark.django_db

TODAY = "Summer 2026"  # tests pin today_term so they don't drift with the clock


def state(**kwargs):
    defaults = {"completed": {"CS 124": "Spring 2026"}, "planned": {}, "max_credits": 17, "today_term": TODAY}
    defaults.update(kwargs)
    return BoardState(**defaults)


def vtypes(violations):
    return [(v.type, v.subject) for v in violations]


def test_clean_single_term(engine):
    s = state(planned={"Fall 2026": ["CS 128", "CS 173", "RHET 105", "PHIL 101"]})
    violations = validate_board(s, engine, check_requirements=False)
    assert violations == []


def test_prereq_order_matters(engine):
    # CS 225 in the SAME term as CS 128 -> prereq not yet completed.
    s = state(planned={"Fall 2026": ["CS 128", "CS 225"]})
    types = vtypes(validate_board(s, engine, check_requirements=False))
    assert ("prereq_unmet", "CS 225") in types
    # In a later term it's fine.
    s2 = state(planned={"Fall 2026": ["CS 128", "CS 173", "RHET 105", "PHIL 101"], "Spring 2027": ["CS 225", "MUS 130", "ECON 102", "CS 407"]})
    types2 = vtypes(validate_board(s2, engine, check_requirements=False))
    assert ("prereq_unmet", "CS 225") not in types2
    # CS 407 needs CS 225: same-term is unmet, but it IS satisfied next term.
    assert ("prereq_unmet", "CS 407") in types2


def test_coreq_same_term_ok(engine):
    base = {"Fall 2026": ["CS 128", "CS 173", "RHET 105", "PHIL 101"]}
    s = state(planned={**base, "Spring 2027": ["CS 225", "CS 233", "PHIL 101"]})
    # CS 233 coreq CS 225 same term -> no coreq violation (PHIL dup is hard though)
    types = vtypes(validate_board(s, engine, check_requirements=False))
    assert ("coreq_unmet", "CS 233") not in types
    assert ("duplicate_placement", "PHIL 101") in types


def test_overload_underload(engine):
    s = state(planned={"Fall 2026": ["CS 128", "CS 173", "CS 225", "RHET 105", "PHIL 101", "MUS 130"]})
    types = vtypes(validate_board(s, engine, check_requirements=False))
    assert ("overload", "Fall 2026") in types
    s2 = state(planned={"Fall 2026": ["CS 128"]})
    assert ("underload", "Fall 2026") in vtypes(validate_board(s2, engine, check_requirements=False))
    # Summer terms are exempt from the underload rule.
    s3 = state(planned={"Summer 2027": ["CS 128"]})
    assert ("underload", "Summer 2027") not in vtypes(validate_board(s3, engine, check_requirements=False))


def test_not_typically_offered(engine):
    s = state(planned={"Spring 2027": ["CS 445"]})  # CS 445 is fall-only
    types = vtypes(validate_board(s, engine, check_requirements=False))
    assert ("not_typically_offered", "CS 445") in types
    # Unknown pattern (CS 128 has none) -> silent.
    assert all(t != "not_typically_offered" for t, subj in types if subj == "CS 128")


def test_requirement_gaps_reported_when_asked(engine):
    s = state(planned={})
    types = vtypes(validate_board(s, engine, check_requirements=True))
    assert ("requirement_gap", "core") in types
    assert ("requirement_gap", "language") not in types  # unmodeled excluded


def test_unknown_course_hard(engine):
    s = state(planned={"Fall 2026": ["XX 999"]})
    violations = validate_board(s, engine, check_requirements=False)
    assert violations[0].severity == "hard"
    assert violations[0].type == "unknown_course"


def test_malformed_term_is_a_hard_violation_not_a_crash(engine):
    """A corrupt/legacy DB term string must not raise out of validate_board —
    it becomes a MALFORMED_OP hard violation, and the rest of the (valid)
    board is still validated normally."""
    s = state(planned={"Not A Term": ["CS 128"], "Fall 2026": ["CS 173"]})
    violations = validate_board(s, engine, check_requirements=False)
    types = vtypes(violations)
    assert ("malformed_op", "Not A Term") in types
    assert violations[0].severity == "hard"
    # The valid term is still processed (no crash, no early return).
    assert all(v.subject != "CS 173" for v in violations)  # CS 173 alone is clean


# --- apply_ops_to_state -------------------------------------------------------


def test_apply_ops_semantics(engine):
    s = state(planned={"Fall 2026": ["CS 128"]})
    ops = parse_ops(
        [
            {"op": "add", "code": "CS 173", "term": "Fall 2026"},
            {"op": "move", "code": "CS 128", "from_term": "Fall 2026", "to_term": "Spring 2027"},
        ]
    )
    new_state, hard = apply_ops_to_state(s, ops)
    assert hard == []
    assert new_state.planned["Fall 2026"] == ["CS 173"]
    assert new_state.planned["Spring 2027"] == ["CS 128"]
    # Original untouched
    assert s.planned["Fall 2026"] == ["CS 128"]


def test_apply_ops_hard_cases(engine):
    s = state(planned={"Fall 2026": ["CS 128"]})
    _, hard = apply_ops_to_state(s, parse_ops([{"op": "add", "code": "CS 128", "term": "Spring 2027"}]))
    assert hard[0].type == "duplicate_placement"
    _, hard = apply_ops_to_state(s, parse_ops([{"op": "remove", "code": "CS 341", "term": "Fall 2026"}]))
    assert hard[0].type == "not_in_plan"
    _, hard = apply_ops_to_state(s, parse_ops([{"op": "add", "code": "CS 173", "term": "Spring 2026"}]))
    assert hard[0].type == "locked_term"
    _, hard = apply_ops_to_state(s, parse_ops([{"op": "add", "code": "CS 124", "term": "Fall 2026"}]))
    assert hard[0].type == "duplicate_placement"  # already completed


def test_edit_credits_requires_the_course_be_placed_there(engine):
    s = state(planned={"Fall 2026": ["CS 128"]})
    _, hard = apply_ops_to_state(
        s, parse_ops([{"op": "edit_credits", "code": "CS 128", "term": "Spring 2027", "credits": 3}])
    )
    assert hard[0].type == "not_in_plan"


def test_edit_credits_allowed_on_a_locked_term(engine):
    # Spring 2026 is locked (before today_term); edit_credits corrects a
    # historical fact, so it must not be gated like add/remove/move are.
    s = state(planned={"Spring 2026": ["CS 128"]})
    new_state, hard = apply_ops_to_state(
        s, parse_ops([{"op": "edit_credits", "code": "CS 128", "term": "Spring 2026", "credits": 3}])
    )
    assert hard == []
    assert new_state.planned["Spring 2026"] == ["CS 128"]  # placement itself is untouched
