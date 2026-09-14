from catalog.prereq_parser import parse_coreqs, parse_group_strings, parse_prose


def test_parse_prose_and_and_or():
    groups, prose = parse_prose("Prerequisite: CS 225 and one of CS 233 or CS 240.")
    assert groups == [["CS 225"], ["CS 233", "CS 240"]]
    assert prose == ""


def test_parse_prose_keeps_unparseable_clause_as_prose():
    groups, prose = parse_prose("Prerequisite: Consent of instructor and CS 225.")
    assert groups == [["CS 225"]]
    assert "consent of instructor" in prose.lower()


def test_parse_prose_empty():
    assert parse_prose("") == ([], "")
    assert parse_prose(None) == ([], "")  # type: ignore[arg-type]


def test_parse_group_strings_semicolon_or_groups():
    parsed, prose = parse_group_strings(["CS 124;CS 125", "MATH 221;MATH 220"])
    assert parsed == [["CS 124", "CS 125"], ["MATH 221", "MATH 220"]]
    assert prose == []


def test_parse_group_strings_unenforceable_member_becomes_prose():
    parsed, prose = parse_group_strings(["Credit;concurrent enrollment in CS 421."])
    assert parsed == []
    assert prose == ["Credit or concurrent enrollment in CS 421"]


# --- parse_coreqs -----------------------------------------------------


def test_parse_coreqs_credit_or_concurrent_registration_singleton():
    groups, prose = parse_coreqs("Credit or concurrent registration in CS 225.")
    assert groups == [["CS 225"]]
    assert prose == ""


def test_parse_coreqs_concurrent_enrollment_or_group():
    groups, prose = parse_coreqs("Concurrent enrollment in MATH 231 or MATH 241.")
    assert groups == [["MATH 231", "MATH 241"]]
    assert prose == ""


def test_parse_coreqs_ignores_unrelated_prereq_prose():
    groups, _prose = parse_coreqs("Prerequisite: CS 225. Credit or concurrent registration in CS 233.")
    assert groups == [["CS 233"]]


def test_parse_coreqs_no_match_returns_empty():
    assert parse_coreqs("Prerequisite: CS 225.") == ([], "")
    assert parse_coreqs("") == ([], "")


def test_parse_coreqs_unenforceable_clause_kept_as_prose():
    groups, prose = parse_coreqs("Concurrent registration in a 400-level CS course.")
    assert groups == []
    assert "400-level" in prose
