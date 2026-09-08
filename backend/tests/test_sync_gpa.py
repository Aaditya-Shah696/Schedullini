"""sync_gpa chunked-transaction commit + correctness of the per-course
avg-GPA aggregation. Uses --csv (a local fixture path); the dataset is a
static CSV, not an LLM, so faking its contents is ordinary fixture-based
plumbing testing, not the house rule's prohibited case."""

from __future__ import annotations

import pytest

from django.core.management import call_command

from catalog.models import GradeDistribution

pytestmark = pytest.mark.django_db

CSV_HEADER = "Year,Term,Subject,Number,A+,A,A-,B+,B,B-,C+,C,C-,D+,D,D-,F,W"


def _csv(rows: list[str]) -> str:
    return "\n".join([CSV_HEADER, *rows]) + "\n"


def _write_csv(tmp_path, text: str):
    path = tmp_path / "gpa.csv"
    path.write_text(text, encoding="utf-8")
    return path


def test_computes_weighted_average_gpa(tmp_path, mini_catalog):
    # CS 124: 10 A's (4.0) and 10 C's (2.0) -> avg 3.0, 20 samples.
    csv_text = _csv(["2024,Fall,CS,124,0,10,0,0,0,0,0,10,0,0,0,0,0,0"])
    path = _write_csv(tmp_path, csv_text)

    call_command("sync_gpa", csv=str(path), chunk_size=1000)

    gd = GradeDistribution.objects.get(course__code="CS 124")
    assert gd.avg_gpa == pytest.approx(3.0)
    assert gd.samples == 20


def test_upsert_overwrites_a_prior_sync(tmp_path, mini_catalog):
    csv_text = _csv(["2024,Fall,CS,124,0,10,0,0,0,0,0,0,0,0,0,0,0,0"])  # all A -> 4.0
    call_command("sync_gpa", csv=str(_write_csv(tmp_path, csv_text)), chunk_size=1000)
    assert GradeDistribution.objects.get(course__code="CS 124").avg_gpa == pytest.approx(4.0)

    csv_text2 = _csv(["2024,Fall,CS,124,0,0,0,0,0,0,0,0,0,0,0,0,10,0"])  # all F -> 0.0
    call_command("sync_gpa", csv=str(_write_csv(tmp_path, csv_text2)), chunk_size=1000)
    gd = GradeDistribution.objects.get(course__code="CS 124")
    assert gd.avg_gpa == pytest.approx(0.0)
    assert GradeDistribution.objects.filter(course__code="CS 124").count() == 1  # updated, not duplicated


def test_skips_courses_not_in_catalog(tmp_path, mini_catalog):
    csv_text = _csv(
        [
            "2024,Fall,CS,124,0,5,0,0,0,0,0,0,0,0,0,0,0,0",
            "2024,Fall,ZZTOP,999,0,5,0,0,0,0,0,0,0,0,0,0,0,0",
        ]
    )
    call_command("sync_gpa", csv=str(_write_csv(tmp_path, csv_text)), chunk_size=1000)

    assert GradeDistribution.objects.filter(course__code="CS 124").exists()
    assert not GradeDistribution.objects.filter(course__code="ZZTOP 999").exists()


def test_rows_split_across_multiple_chunks_all_commit(tmp_path, mini_catalog):
    """The write loop batches into --chunk-size transactions instead of one
    giant one; a small chunk size forcing several transactions must still
    land every row."""
    rows = [
        "2024,Fall,CS,124,0,10,0,0,0,0,0,0,0,0,0,0,0,0",
        "2024,Fall,CS,128,0,0,10,0,0,0,0,0,0,0,0,0,0,0",
    ]
    call_command("sync_gpa", csv=str(_write_csv(tmp_path, _csv(rows))), chunk_size=1)  # force 2 separate transactions

    assert GradeDistribution.objects.filter(course__code="CS 124").exists()
    assert GradeDistribution.objects.filter(course__code="CS 128").exists()


def test_rows_with_zero_total_samples_are_ignored(tmp_path, mini_catalog):
    csv_text = _csv(["2024,Fall,CS,124,0,0,0,0,0,0,0,0,0,0,0,0,0,0"])  # no grades at all
    call_command("sync_gpa", csv=str(_write_csv(tmp_path, csv_text)), chunk_size=1000)
    assert not GradeDistribution.objects.filter(course__code="CS 124").exists()
