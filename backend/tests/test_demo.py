"""The public demo: isolated sample students, no sign-up, no chat."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from django.core.cache import cache
from django.core.management import call_command
from django.test import Client
from django.utils import timezone

from accounts import demo
from accounts.models import Profile
from planning.models import Plan

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _fresh_cache():
    cache.clear()


@pytest.fixture
def demo_on(settings):
    settings.DEMO_MODE = True
    return settings


def _post(client, path, body=None):
    return client.post(path, data=json.dumps(body or {}), content_type="application/json")


def _start(major=""):
    r = _post(Client(), "/api/demo", {"major": major})
    assert r.status_code == 201, r.content
    return Client(HTTP_AUTHORIZATION=f"Bearer {r.json()['token']}")


def test_off_by_default(mini_catalog, settings):
    settings.DEMO_MODE = True
    token = demo.make_token("11111111-1111-4111-8111-111111111111")
    settings.DEMO_MODE = False
    assert Client().get("/api/demo").json() == {"enabled": False, "majors": []}
    assert _post(Client(), "/api/demo").status_code == 404
    assert Client(HTTP_AUTHORIZATION=f"Bearer {token}").get("/api/plan").status_code == 401


def test_visitor_generates_regenerates_and_undoes(mini_catalog, demo_on):
    assert Client().get("/api/demo").json() == {"enabled": True, "majors": ["Computer Science"]}
    client = _start()

    r = _post(client, "/api/plan/generate")
    assert r.status_code == 200, r.content
    assert r.json()["applied"] and r.json()["unplaced"] == []
    planned = [c["code"] for t in client.get("/api/plan").json()["terms"] if not t["locked"] for c in t["cards"]]
    assert "CS 341" in planned

    again = _post(client, "/api/plan/generate")
    assert again.status_code == 428  # won't replace a filled board without asking
    assert _post(client, "/api/plan/generate", {"confirm_token": again.json()["token"]}).status_code == 200
    assert _post(client, "/api/plan/undo").status_code == 200


def test_visitors_do_not_share_a_board(mini_catalog, demo_on):
    first, second = _start(), _start()
    _post(first, "/api/plan/generate")
    assert not any(t["cards"] for t in second.get("/api/plan").json()["terms"] if not t["locked"])


@pytest.mark.parametrize("path", ["/api/chat/threads", "/api/transcripts", "/api/planner", "/api/me2"])
def test_demo_token_only_opens_the_planner_and_catalog(mini_catalog, demo_on, path):
    token = _start().defaults["HTTP_AUTHORIZATION"].removeprefix("Bearer ")
    assert demo.verify_demo_token(token, path) is None
    assert demo.verify_demo_token(token, "/api/plan/edits")


def test_demo_cannot_open_the_paid_chat(mini_catalog, demo_on):
    client = _start()
    assert client.get("/api/chat/threads").status_code == 401
    assert _post(client, "/api/chat/threads").status_code == 401
    assert _post(client, "/api/transcripts").status_code == 401


def test_tampered_and_expired_tokens_are_refused(mini_catalog, demo_on):
    token = _start().defaults["HTTP_AUTHORIZATION"].removeprefix("Bearer ")
    other = "22222222-2222-4222-8222-222222222222"
    forged = demo.TOKEN_PREFIX + other + token[len(demo.TOKEN_PREFIX) + len(other) :]
    assert demo.verify_demo_token(token, "/api/plan")
    assert demo.verify_demo_token(forged, "/api/plan") is None
    demo_on.DEMO_SESSION_HOURS = 0
    assert demo.verify_demo_token(token, "/api/plan") is None


def test_a_lost_sample_student_is_signed_out_not_recreated_blank(mini_catalog, demo_on):
    client = _start()
    assert client.get("/api/plan").status_code == 200
    Profile.objects.filter(email=demo.DEMO_EMAIL).delete()
    assert client.get("/api/plan").status_code == 401
    assert not Profile.objects.exists()


def test_unknown_major_is_refused(mini_catalog, demo_on):
    assert _post(Client(), "/api/demo", {"major": "Wizardry"}).status_code == 400


def test_sweep_deletes_only_expired_demo_students(mini_catalog, demo_on, student):
    real, _ = student
    _post(_start(), "/api/plan/generate")
    fresh = _start().get("/api/me").json()["user_id"]
    old = Profile.objects.filter(email=demo.DEMO_EMAIL).exclude(user_id=fresh).get()
    long_ago = timezone.now() - timedelta(hours=25)
    Profile.objects.filter(user_id__in=[old.user_id, real.user_id]).update(created_at=long_ago)

    call_command("sweep_expired", dry_run=True, verbosity=0)
    assert Profile.objects.filter(pk=old.pk).exists()
    call_command("sweep_expired", verbosity=0)
    assert not Profile.objects.filter(pk=old.pk).exists()
    assert not Plan.objects.filter(user_id=old.user_id).exists()
    assert Profile.objects.filter(user_id__in=[fresh, real.user_id]).count() == 2


@pytest.mark.real_data
def test_every_major_works_in_the_demo(real_catalog, demo_on):
    majors = demo.demo_majors()
    assert majors == ["Computer Science", "Computer Science + Mathematics"]
    copy = Client().post("/api/demo", {"major": "Computer Science + Economics"}, content_type="application/json")
    assert copy.status_code == 400
    for major in majors:
        r = _post(_start(major), "/api/plan/generate")
        body = r.json()
        assert r.status_code == 200, (major, body)
        assert body["unplaced"] == [], (major, body)
        assert body["violations"] == [], (major, body)
        cache.clear()
