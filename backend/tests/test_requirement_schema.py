from pathlib import Path

import pytest

from catalog.requirement_schema import (
    load_spec_with_extends,
    parse_yaml,
    referential_errors,
    resolve_extends,
)

VALID_YAML = """
major: Test Major
catalog_year: "2024"
total_credits: 120
requirements:
  - key: core
    label: Core
    kind: course_list
    n_required: 2
    min_credits: 6
    courses:
      - { code: CS 124 }
      - { code: CS 173, alts: [MATH 213] }
  - key: notes
    label: Advisory
    kind: unmodeled
    unmodeled: Talk to your advisor.
"""


def test_valid_yaml_parses():
    spec = parse_yaml(VALID_YAML)
    assert spec.total_credits == 120
    assert spec.requirements[0].courses[1].alts == ["MATH 213"]


@pytest.mark.parametrize(
    "mutation, needle",
    [
        ("n_required: 2", "n_required: 5"),  # exceeds listed courses
        ("kind: course_list", "kind: nonsense"),
        ('catalog_year: "2024"\ntotal_credits: 120', 'catalog_year: "2024"\ntotal_credits: 500'),
    ],
)
def test_schema_rejects(mutation, needle):
    bad = VALID_YAML.replace(mutation, needle)
    with pytest.raises(ValueError):  # ValueError or pydantic's ValidationError (a ValueError subclass)
        parse_yaml(bad)


def test_duplicate_keys_rejected():
    bad = VALID_YAML.replace("key: notes", "key: core")
    with pytest.raises(ValueError):  # ValueError or pydantic's ValidationError (a ValueError subclass)
        parse_yaml(bad)


def test_referential_check_flags_unknown_codes():
    spec = parse_yaml(VALID_YAML)
    errors = referential_errors(spec, known_codes={"CS 124", "CS 173"}, known_gened_keys=set())
    assert any("MATH 213" in e for e in errors)
    assert referential_errors(spec, known_codes={"CS 124", "CS 173", "MATH 213"}, known_gened_keys=set()) == []


def test_shipped_yaml_files_parse():
    data_dir = Path(__file__).resolve().parents[1] / "requirements_data"
    files = list(data_dir.glob("*.yaml"))
    assert files, "requirements_data/ should ship at least one curated YAML"
    for path in files:
        spec = parse_yaml(path.read_text(encoding="utf-8"))
        assert spec.requirements or spec.extends, f"{path.name}: no requirements and no extends"


def test_shipped_yaml_files_resolve_with_extends():
    """Every shipped YAML — including ones using extends: — must resolve
    end-to-end via load_spec_with_extends, the same path load_requirements
    actually uses."""
    data_dir = Path(__file__).resolve().parents[1] / "requirements_data"
    for path in data_dir.glob("*.yaml"):
        resolved = load_spec_with_extends(path, data_dir)
        assert resolved.requirements
        assert resolved.extends is None  # fully resolved


# -- extends: -----------------------------------------------------------

BASE_YAML = """
major: Base Major
catalog_year: "2024"
total_credits: 120
requirements:
  - key: core
    label: Core
    kind: course_list
    n_required: 2
    min_credits: 6
    courses:
      - { code: CS 124 }
      - { code: CS 173 }
  - key: electives
    label: Electives
    kind: unmodeled
    unmodeled: Pick some electives.
  - key: comp_1
    label: Composition I
    kind: gened_category
    gened_key: comp_1
    n_required: 1
    min_credits: 4
"""

CHILD_YAML = """
major: Child Major
catalog_year: "2024"
total_credits: 90
extends: base
requirements:
  - key: electives
    label: Overridden Electives
    kind: course_list
    n_required: 1
    min_credits: 3
    courses:
      - { code: CS 225 }
  - key: extra
    label: Extra Requirement
    kind: unmodeled
    unmodeled: Something new the base never had.
"""


def test_extends_merges_requirements():
    """A child requirement with a key matching the base REPLACES it; a new
    key is APPENDED; base requirements the child never mentions (comp_1
    here) pass through UNCHANGED. major/catalog_year/total_credits always
    come from the child, never the base."""
    base = parse_yaml(BASE_YAML)
    child = parse_yaml(CHILD_YAML)

    merged = resolve_extends(child, base)

    assert merged.major == "Child Major"
    assert merged.catalog_year == "2024"
    assert merged.total_credits == 90
    assert merged.extends is None

    by_key = {r.key: r for r in merged.requirements}
    assert set(by_key) == {"core", "electives", "comp_1", "extra"}
    assert by_key["core"].courses[0].code == "CS 124"  # untouched from base
    assert by_key["comp_1"].gened_key == "comp_1"  # untouched from base
    assert by_key["electives"].kind == "course_list"  # replaced, not merged field-by-field
    assert by_key["electives"].courses[0].code == "CS 225"
    assert by_key["extra"].label == "Extra Requirement"  # appended
    # Order: base order preserved, then appended new keys.
    assert [r.key for r in merged.requirements] == ["core", "electives", "comp_1", "extra"]


def test_load_spec_with_extends_resolves_from_disk(tmp_path):
    (tmp_path / "base.yaml").write_text(BASE_YAML, encoding="utf-8")
    (tmp_path / "child.yaml").write_text(CHILD_YAML, encoding="utf-8")

    resolved = load_spec_with_extends(tmp_path / "child.yaml", tmp_path)

    assert resolved.major == "Child Major"
    assert {r.key for r in resolved.requirements} == {"core", "electives", "comp_1", "extra"}


def test_load_spec_with_extends_missing_base_raises(tmp_path):
    (tmp_path / "child.yaml").write_text(CHILD_YAML, encoding="utf-8")
    with pytest.raises(ValueError, match="does not exist"):
        load_spec_with_extends(tmp_path / "child.yaml", tmp_path)


def test_load_spec_with_extends_detects_circular_chain(tmp_path):
    (tmp_path / "a.yaml").write_text(BASE_YAML.replace("total_credits: 120", "total_credits: 120\nextends: b"), encoding="utf-8")
    (tmp_path / "b.yaml").write_text(BASE_YAML.replace("total_credits: 120", "total_credits: 120\nextends: a"), encoding="utf-8")
    with pytest.raises(ValueError, match="circular extends"):
        load_spec_with_extends(tmp_path / "a.yaml", tmp_path)


def test_referential_errors_checked_against_resolved_spec():
    """Referential validation (unknown codes / gened keys) must run against
    the fully-resolved merged spec — a code that's only valid because the
    base contributed it must still be checked."""
    base = parse_yaml(BASE_YAML)
    child = parse_yaml(CHILD_YAML)
    merged = resolve_extends(child, base)

    errors = referential_errors(merged, known_codes={"CS 225"}, known_gened_keys={"comp_1"})
    assert any("CS 124" in e for e in errors)  # from the untouched base "core" requirement
    assert not any("CS 225" in e for e in errors)


def test_omit_drops_an_inherited_requirement():
    base = parse_yaml(BASE_YAML)
    child = parse_yaml(CHILD_YAML.replace("extends: base", "extends: base\nomit: [comp_1]"))
    assert [r.key for r in resolve_extends(child, base).requirements] == ["core", "electives", "extra"]

    typo = parse_yaml(CHILD_YAML.replace("extends: base", "extends: base\nomit: [comp_2]"))
    with pytest.raises(ValueError, match="comp_2"):
        resolve_extends(typo, base)
    with pytest.raises(ValueError):
        parse_yaml(BASE_YAML + "omit: [core]\n")
