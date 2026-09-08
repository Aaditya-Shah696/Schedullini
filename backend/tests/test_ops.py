import pytest

from core.exceptions import MalformedInput
from core.ops import PlanOp, invert_ops, parse_ops


def test_parse_normalizes_codes_and_terms():
    ops = parse_ops([{"op": "add", "code": "cs  225", "term": "fall 2026"}])
    assert ops[0].code == "CS 225"
    assert ops[0].term == "Fall 2026"


@pytest.mark.parametrize(
    "raw",
    [
        [],
        "not a list",
        [{"op": "add"}],  # missing code/term
        [{"op": "move", "code": "CS 225", "from_term": "Fall 2026"}],  # missing to_term
        [{"op": "move", "code": "CS 225", "from_term": "Fall 2026", "to_term": "Fall 2026"}],
        [{"op": "clear_term"}],
        [{"op": "explode", "code": "CS 225", "term": "Fall 2026"}],
        [{"op": "add", "code": "CS 225", "term": "Fall 2026", "extra": 1}],
        [{"op": "edit_credits", "term": "Fall 2026"}],  # missing code
        [{"op": "edit_credits", "code": "CS 498", "term": "Fall 2026", "credits": 25}],  # out of range
        [{"op": "edit_credits", "code": "CS 498", "term": "Fall 2026", "credits": -1}],
    ],
)
def test_malformed_batches_raise(raw):
    with pytest.raises(MalformedInput):
        parse_ops(raw)


def test_edit_credits_parses_and_clears():
    ops = parse_ops([{"op": "edit_credits", "code": "cs 498", "term": "fall 2026", "credits": 3}])
    assert ops[0].code == "CS 498"
    assert ops[0].credits == 3
    # Omitting credits is valid — it means "clear the override".
    cleared = parse_ops([{"op": "edit_credits", "code": "CS 498", "term": "Fall 2026"}])
    assert cleared[0].credits is None


def test_invert_round_trip_shapes():
    ops = parse_ops(
        [
            {"op": "add", "code": "CS 225", "term": "Fall 2026"},
            {"op": "move", "code": "CS 128", "from_term": "Fall 2026", "to_term": "Spring 2027"},
            {"op": "remove", "code": "CS 173", "term": "Spring 2027"},
            {"op": "clear_term", "term": "Fall 2027"},
        ]
    )
    inverse = invert_ops(ops, cleared_courses={"Fall 2027": ["CS 341", "CS 407"]})
    # Reversed order: clear_term restores first, then re-add, then move back, then remove.
    assert inverse[0] == {"op": "add", "code": "CS 341", "term": "Fall 2027"}
    assert inverse[1] == {"op": "add", "code": "CS 407", "term": "Fall 2027"}
    assert inverse[2] == {"op": "add", "code": "CS 173", "term": "Spring 2027"}
    assert inverse[3] == {"op": "move", "code": "CS 128", "from_term": "Spring 2027", "to_term": "Fall 2026"}
    assert inverse[4] == {"op": "remove", "code": "CS 225", "term": "Fall 2026"}


def test_invert_edit_credits_restores_prior_value():
    ops = parse_ops([{"op": "edit_credits", "code": "CS 498", "term": "Spring 2026", "credits": 3}])
    # prior_credits keyed by op index; None means "had no override before".
    inverse = invert_ops(ops, cleared_courses={}, prior_credits={0: None})
    assert inverse == [{"op": "edit_credits", "code": "CS 498", "term": "Spring 2026", "credits": None}]
    inverse2 = invert_ops(ops, cleared_courses={}, prior_credits={0: 1.0})
    assert inverse2 == [{"op": "edit_credits", "code": "CS 498", "term": "Spring 2026", "credits": 1.0}]


def test_batch_size_cap():
    with pytest.raises(MalformedInput):
        parse_ops([{"op": "add", "code": f"CS {i}", "term": "Fall 2026"} for i in range(101, 202)])


def test_structural_check_direct():
    op = PlanOp(op="add", code="CS 225", term="Fall 2026")
    assert op.structural_check() is None
