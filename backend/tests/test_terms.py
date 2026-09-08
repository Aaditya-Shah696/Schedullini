import pytest

from core.exceptions import MalformedInput
from core.terms import (
    Term,
    grad_term_from_date,
    normalize_term,
    term_sort_key,
    terms_between,
)


def test_normalize_and_case():
    assert normalize_term("fall 2026") == "Fall 2026"
    assert normalize_term("  SPRING   2027 ") == "Spring 2027"


@pytest.mark.parametrize("bad", ["Autumn 2026", "Fall", "2026", "", "Fall 26"])
def test_invalid_terms_raise(bad):
    with pytest.raises(MalformedInput):
        normalize_term(bad)


def test_ordering():
    assert term_sort_key("Spring 2027") < term_sort_key("Summer 2027") < term_sort_key("Fall 2027")
    assert term_sort_key("Fall 2026") < term_sort_key("Spring 2027")


def test_next_skips_summer_by_default():
    assert str(Term.parse("Spring 2027").next()) == "Fall 2027"
    assert str(Term.parse("Fall 2026").next()) == "Spring 2027"
    assert str(Term.parse("Spring 2027").next(include_summer=True)) == "Summer 2027"


def test_terms_between_includes_grad_term():
    # Graduating "Spring 2028" (May ceremony) means Spring 2028 is the final
    # ENROLLED semester — it must be part of the plannable horizon.
    assert terms_between("Fall 2026", "Spring 2028") == [
        "Fall 2026",
        "Spring 2027",
        "Fall 2027",
        "Spring 2028",
    ]
    assert terms_between("Fall 2026", "Fall 2027", include_summer=True) == [
        "Fall 2026",
        "Spring 2027",
        "Summer 2027",
        "Fall 2027",
    ]
    assert terms_between("Fall 2026", "Fall 2026") == ["Fall 2026"]
    assert terms_between("Fall 2028", "Spring 2028") == []  # grad before start


def test_terms_between_skips_summer_start_when_not_included():
    # a Summer start term must not itself be emitted when include_summer=False — it isn't enrollable in that mode
    assert terms_between("Summer 2026", "Spring 2027", include_summer=False) == [
        "Fall 2026",
        "Spring 2027",
    ]
    # include_summer=True keeps the Summer start term as usual.
    assert terms_between("Summer 2026", "Fall 2026", include_summer=True) == [
        "Summer 2026",
        "Fall 2026",
    ]


def test_grad_term_from_date():
    assert grad_term_from_date("2028-05") == "Spring 2028"
    assert grad_term_from_date("2028-12-15") == "Fall 2028"
    assert grad_term_from_date("2028-07") == "Summer 2028"
    assert grad_term_from_date("Spring 2028") == "Spring 2028"
    with pytest.raises(MalformedInput):
        grad_term_from_date("sometime in 2028")
