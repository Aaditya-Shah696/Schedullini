"""The details form: setting up a planner without the AI advisor."""

import json

import pytest
from django.core.files.base import ContentFile

from accounts.models import CompletedCourse
from transcripts.models import Transcript

pytestmark = pytest.mark.django_db

DETAILS = {
    "major": "Computer Science", "start_term": "Fall 2026", "grad_term": "Spring 2030", "max_credits": 17,
    "completed": {"cs  124": "Spring 2026", "MATH 221": ""},
}


def save(client, **changes):
    return client.post("/api/me", data=json.dumps({**DETAILS, **changes}), content_type="application/json")


def test_details_are_enough_to_generate_a_plan(auth_client):
    saved = save(auth_client)
    assert saved.status_code == 200, saved.content
    assert saved.json()["major"] == "Computer Science"
    assert {c["code"]: c["term"] for c in saved.json()["completed"]} == {"CS 124": "Spring 2026", "MATH 221": ""}
    assert auth_client.get("/api/me").json() == saved.json()

    plan = auth_client.post("/api/plan/generate", data="{}", content_type="application/json")
    assert plan.status_code == 200, plan.content
    assert plan.json()["applied"]


def test_saving_replaces_the_list_but_keeps_what_is_known_about_a_course(auth_client, student):
    profile, _ = student
    CompletedCourse.objects.filter(profile=profile, code="CS 124").update(source="transcript", credits_override=2)
    CompletedCourse.objects.create(profile=profile, code="ZZ 101", term="", source="transcript")  # not in the catalog

    assert save(auth_client, completed={"CS 124": "Spring 2026", "ZZ 101": ""}).status_code == 200
    rows = {c.code: c for c in profile.completed_courses.all()}
    assert rows.keys() == {"CS 124", "ZZ 101"}
    assert (rows["CS 124"].source, rows["CS 124"].credits_override) == ("transcript", 2)


def test_saving_a_transcript_records_what_was_kept(auth_client, student):
    user_id = student[0].user_id
    transcript = Transcript.objects.create(
        user_id=user_id,
        status="parsed",
        file=ContentFile(b"%PDF-", name="t.pdf"),
        parsed={"terms": {"Spring 2026": ["CS 124", "ZZ 999"], "": ["MATH 221"]}},
    )
    refused = save(auth_client, completed={"YY 101": ""}, transcript_id=str(transcript.id))
    assert refused.status_code == 400  # in neither the catalog nor the transcript

    kept = {"CS 124": "Fall 2025", "ZZ 999": "Spring 2026", "CS 128": ""}  # one corrected, one dropped, one added
    saved = save(auth_client, completed=kept, transcript_id=str(transcript.id))
    assert saved.status_code == 200, saved.content
    rows = {c.code: (c.term, c.source) for c in CompletedCourse.objects.filter(profile__user_id=user_id)}
    assert rows == {
        "CS 124": ("Fall 2025", "manual"),  # already on the profile
        "ZZ 999": ("Spring 2026", "transcript"),
        "CS 128": ("", "manual"),
    }
    transcript.refresh_from_db()
    assert transcript.status == "confirmed"


@pytest.mark.parametrize(
    "changes, message",
    [
        ({"major": "Wizardry"}, "unknown major"),
        ({"grad_term": "Spring 2026"}, "before the first term"),
        ({"start_term": "Autumn 2026"}, "invalid term"),
        ({"max_credits": 40}, "between 6 and 24"),
        ({"completed": {"CS 999": ""}}, "not in the catalog: CS 999"),
        ({"completed": {"CS 128": "Fall 2090"}}, "hasn't happened yet"),
    ],
)
def test_bad_details_change_nothing(auth_client, changes, message):
    before = auth_client.get("/api/me").json()
    refused = save(auth_client, **changes)
    assert refused.status_code == 400
    assert message in refused.json()["message"]
    assert auth_client.get("/api/me").json() == before


def test_chat_is_only_offered_with_a_key_for_the_chosen_provider(auth_client, settings):
    settings.LLM_PROVIDER, settings.GEMINI_API_KEY, settings.ANTHROPIC_API_KEY = "gemini", "", "k"
    assert auth_client.get("/api/me").json()["chat_available"] is False
    settings.LLM_PROVIDER = "anthropic"
    assert auth_client.get("/api/me").json()["chat_available"] is True
