import json

import pytest
from django.core.cache import cache
from django.test import Client, override_settings

from core.http import client_ip

pytestmark = pytest.mark.django_db


def post(client, path, body):
    return client.post(path, data=json.dumps(body), content_type="application/json")


def test_plan_roundtrip(auth_client):
    plan = auth_client.get("/api/plan").json()
    assert plan["plan_version"] == 0
    assert any(t["term"] == "Spring 2026" and t["locked"] for t in plan["terms"])  # completed CS 124

    r = post(auth_client, "/api/plan/edits", {"ops": [{"op": "add", "code": "CS 128", "term": "Fall 2026"}], "plan_version": 0})
    assert r.status_code == 200
    body = r.json()
    assert body["plan_version"] == 1 and body["applied"]

    plan2 = auth_client.get("/api/plan").json()
    fall = next(t for t in plan2["terms"] if t["term"] == "Fall 2026")
    assert [c["code"] for c in fall["cards"]] == ["CS 128"]
    assert fall["cards"][0]["title"] == "Intro to CS II"  # real title, not fabricated


def test_plan_includes_empty_horizon_terms(auth_client):
    """A fresh plan renders every enrollable term (start..grad inclusive) as
    an empty column."""
    plan = auth_client.get("/api/plan").json()
    terms = [t["term"] for t in plan["terms"]]
    # student fixture: start Fall 2026, grad Fall 2028
    for expected in ("Fall 2026", "Spring 2027", "Fall 2027", "Spring 2028", "Fall 2028"):
        assert expected in terms, terms
    assert "Summer 2027" not in terms  # summers only when they hold courses
    empty_fall = next(t for t in plan["terms"] if t["term"] == "Fall 2026")
    assert empty_fall["cards"] == []
    assert empty_fall["locked"] is False
    assert empty_fall["credits"] == 0


def test_edits_version_conflict_409(auth_client):
    post(auth_client, "/api/plan/edits", {"ops": [{"op": "add", "code": "CS 128", "term": "Fall 2026"}]})
    r = post(auth_client, "/api/plan/edits", {"ops": [{"op": "add", "code": "CS 173", "term": "Fall 2026"}], "plan_version": 0})
    assert r.status_code == 409
    assert r.json()["error"] == "version_conflict"


def test_plan_reports_latest_undoable_event_id(auth_client):
    """GET /api/plan reports which event_id is undoable, so an older diff
    card's Undo button can be disabled instead of undoing the wrong batch."""
    plan = auth_client.get("/api/plan").json()
    assert plan["latest_undoable_event_id"] is None  # nothing to undo yet

    r1 = post(auth_client, "/api/plan/edits", {"ops": [{"op": "add", "code": "CS 128", "term": "Fall 2026"}], "plan_version": 0})
    event1 = r1.json()["event_id"]
    assert auth_client.get("/api/plan").json()["latest_undoable_event_id"] == event1

    r2 = post(auth_client, "/api/plan/edits", {"ops": [{"op": "add", "code": "CS 173", "term": "Fall 2026"}], "plan_version": 1})
    event2 = r2.json()["event_id"]
    assert auth_client.get("/api/plan").json()["latest_undoable_event_id"] == event2

    post(auth_client, "/api/plan/undo", {"plan_version": 2})
    # event2 undone -> event1 is the newest not-undone event again.
    assert auth_client.get("/api/plan").json()["latest_undoable_event_id"] == event1


def test_edits_diff_carries_card_data(auth_client):
    """diff carries title/credits/geneds, matching the agent tool path — no
    client-side refetch needed."""
    r = post(auth_client, "/api/plan/edits", {"ops": [{"op": "add", "code": "CS 128", "term": "Fall 2026"}]})
    assert r.status_code == 200
    diff = r.json()["diff"]
    assert diff == [
        {"op": "add", "code": "CS 128", "term": "Fall 2026", "title": "Intro to CS II", "credits": 3.0, "geneds": []}
    ]


def test_edits_hard_violation_422(auth_client):
    r = post(auth_client, "/api/plan/edits", {"ops": [{"op": "add", "code": "XX 999", "term": "Fall 2026"}]})
    assert r.status_code == 422
    assert r.json()["violations"][0]["type"] == "unknown_course"


def test_edits_malformed_400(auth_client):
    r = post(auth_client, "/api/plan/edits", {"ops": [{"op": "add"}]})
    assert r.status_code == 400


def test_undo_endpoint(auth_client):
    post(auth_client, "/api/plan/edits", {"ops": [{"op": "add", "code": "CS 128", "term": "Fall 2026"}]})
    r = post(auth_client, "/api/plan/undo", {})
    assert r.status_code == 200
    plan = auth_client.get("/api/plan").json()
    fall = [t for t in plan["terms"] if t["term"] == "Fall 2026"]
    assert not fall or fall[0]["cards"] == []


def test_progress_endpoint(auth_client):
    r = auth_client.get("/api/plan/progress").json()
    keys = {req["key"] for req in r["requirements"]}
    assert {"core", "tech_electives", "humanities", "comp_1", "language"} <= keys
    lang = next(req for req in r["requirements"] if req["key"] == "language")
    assert lang["computed"] is False
    assert r["required_credits"] == 40


def test_progress_reports_catalog_year_fallback(auth_client, student):
    """A catalog_year with no requirement data must show its fallback in the
    API response, never substitute silently."""
    profile, _ = student
    profile.catalog_year = "2099"  # no RequirementSet exists for this year
    profile.save(update_fields=["catalog_year"])

    r = auth_client.get("/api/plan/progress").json()
    assert "catalog_year_note" in r
    assert "2024" in r["catalog_year_note"]  # fell back to the only set that exists
    assert "2099" in r["catalog_year_note"]  # names what the profile actually asked for
    # requirements still resolve normally via the fallback set
    assert any(req["key"] == "core" for req in r["requirements"])


def test_progress_no_note_when_catalog_year_matches(auth_client):
    r = auth_client.get("/api/plan/progress").json()
    assert "catalog_year_note" not in r


def test_catalog_endpoints(auth_client):
    r = auth_client.get("/api/catalog/courses?q=data&limit=5").json()
    assert any(c["code"] == "CS 225" for c in r["courses"])
    detail = auth_client.get("/api/catalog/courses/CS 225").json()
    assert detail["prereqs"] == [["CS 128"], ["CS 173", "MATH 213"]]
    majors = auth_client.get("/api/catalog/majors").json()
    assert majors["majors"][0]["name"] == "Computer Science"
    missing = auth_client.get("/api/catalog/courses/ZZ 000")
    assert missing.status_code == 404


def test_majors_endpoint_hides_inactive(auth_client, mini_catalog):
    """An inactive major (no RequirementSet) must not be offered as
    selectable."""
    from catalog.models import Major

    Major.objects.create(name="Computer Science + Nothing", slug="cs-plus-nothing", active=False)

    majors = auth_client.get("/api/catalog/majors").json()["majors"]
    names = {m["name"] for m in majors}
    assert "Computer Science" in names
    assert "Computer Science + Nothing" not in names


def test_me_endpoint(auth_client, student):
    r = auth_client.get("/api/me").json()
    assert r["major"] == "Computer Science"
    assert r["grad_term"] == "Fall 2028"


def test_unauthenticated_401(client, mini_catalog):
    assert client.get("/api/plan").status_code == 401
    assert client.get("/api/catalog/courses").status_code == 401


def test_stale_run_active_is_reclaimed(student):
    """A run_active lock older than AGENT_TURN_TIMEOUT_SECONDS is presumed
    abandoned and reclaimed, not 409'd forever. A fresh lock still rejects a
    concurrent send."""
    import datetime

    from django.conf import settings
    from django.utils import timezone

    from agentchat.models import ChatThread
    from agentchat.views import MessageBody, _prepare_turn
    from core.exceptions import RunAlreadyActive

    profile, plan = student
    thread = ChatThread.objects.create(user_id=profile.user_id, plan=plan)

    # Fresh lock: rejected.
    ChatThread.objects.filter(pk=thread.pk).update(run_active=True, run_started_at=timezone.now())
    with pytest.raises(RunAlreadyActive):
        _prepare_turn(str(profile.user_id), str(thread.pk), MessageBody(text="hi"))

    # Stale lock (older than the timeout): reclaimed, not rejected.
    stale_start = timezone.now() - datetime.timedelta(seconds=settings.AGENT_TURN_TIMEOUT_SECONDS + 1)
    ChatThread.objects.filter(pk=thread.pk).update(run_active=True, run_started_at=stale_start)
    reclaimed_thread, text = _prepare_turn(str(profile.user_id), str(thread.pk), MessageBody(text="hi again"))
    assert text == "hi again"
    reclaimed_thread.refresh_from_db()
    assert reclaimed_thread.run_active is True  # the reclaiming call now owns it
    assert reclaimed_thread.run_started_at > stale_start


def test_thread_create_and_resume(auth_client):
    created = auth_client.post("/api/chat/threads", content_type="application/json")
    assert created.status_code == 201
    thread_id = created.json()["id"]
    detail = auth_client.get(f"/api/chat/threads/{thread_id}").json()
    assert detail["messages"] == []
    assert detail["events"] == []
    listing = auth_client.get("/api/chat/threads").json()
    assert any(t["id"] == thread_id for t in listing["threads"])


def test_thread_detail_includes_events_for_resume(auth_client, student):
    """Thread resume rebuilds diff cards, not just message text — events
    (and undone status) must round-trip."""
    from agentchat.models import ChatMessage, ChatThread
    from planning import services

    profile, _plan = student
    created = auth_client.post("/api/chat/threads", content_type="application/json")
    thread_id = created.json()["id"]
    thread = ChatThread.objects.get(id=thread_id)

    turn_id = "turn-resume-1"
    ChatMessage.objects.create(thread=thread, role="user", display_text="add CS 128", turn_id=turn_id, raw=[])
    ChatMessage.objects.create(thread=thread, role="assistant", display_text="Added it.", turn_id=turn_id, raw=[])

    from core.ops import parse_ops

    result = services.apply_batch(
        str(profile.user_id), parse_ops([{"op": "add", "code": "CS 128", "term": "Fall 2026"}]),
        actor="agent", turn_id=turn_id,
    )

    detail = auth_client.get(f"/api/chat/threads/{thread_id}").json()
    assert len(detail["events"]) == 1
    event = detail["events"][0]
    assert event["event_id"] == result["event_id"]
    assert event["turn_id"] == turn_id
    assert event["undone"] is False
    assert event["ops"] == [{"op": "add", "code": "CS 128", "term": "Fall 2026"}]

    services.undo_last(str(profile.user_id))
    detail2 = auth_client.get(f"/api/chat/threads/{thread_id}").json()
    assert len(detail2["events"]) == 1  # the system undo-echo row is excluded, not a second card
    assert detail2["events"][0]["undone"] is True


@override_settings(API_RATE_LIMIT_PER_MINUTE=3)
def test_anon_requests_rate_limited(client: Client):
    """Unauthenticated requests must be rate-limited by IP before the auth
    check runs, same as an authenticated request is limited by user id."""
    cache.clear()  # each fixed-window bucket is keyed by view+identity+minute; start clean
    responses = [client.get("/api/me") for _ in range(3)]
    assert all(r.status_code == 401 for r in responses)  # under the limit: real auth failures

    limited = client.get("/api/me")
    assert limited.status_code == 429
    assert limited.json()["error"] == "rate_limited"


@override_settings(API_RATE_LIMIT_PER_MINUTE=3)
def test_rate_limit_is_per_identity_not_global(auth_client):
    """Anonymous (IP-keyed) and authenticated buckets must not share a
    counter. `auth_client` mutates the shared `client` fixture in place, so
    a separate Client() is used for the anonymous leg."""
    cache.clear()
    anon = Client()
    for _ in range(3):
        assert anon.get("/api/me").status_code == 401
    assert anon.get("/api/me").status_code == 429

    # a different identity still has its own, un-exhausted bucket
    assert auth_client.get("/api/me").status_code == 200


@override_settings(API_RATE_LIMIT_PER_MINUTE=3, TRUSTED_PROXY_COUNT=1)
def test_visitors_behind_a_proxy_are_limited_separately(client: Client):
    cache.clear()

    def status(forwarded):
        return client.get("/api/me", REMOTE_ADDR="10.0.0.1", HTTP_X_FORWARDED_FOR=forwarded).status_code

    # Inventing an address on the left doesn't earn a fresh allowance.
    assert [status(f"9.9.9.{n}, 203.0.113.5") for n in range(4)] == [401, 401, 401, 429]
    assert status("203.0.113.6") == 401


@pytest.mark.parametrize(
    "hops, forwarded, expected",
    [
        (0, "203.0.113.5", "10.0.0.1"),  # no proxy: the header is the visitor's own claim
        (1, "9.9.9.9, 203.0.113.5", "203.0.113.5"),
        (2, "9.9.9.9, 203.0.113.5, 172.16.0.1", "203.0.113.5"),
        (2, "203.0.113.5", "10.0.0.1"),  # skipped a proxy
        (1, None, "10.0.0.1"),
        (1, "unknown", "10.0.0.1"),
        (1, "203.0.113.5:4711", "203.0.113.5"),
        (1, "[2001:db8:1:2:3::4]:4711", "2001:db8:1:2::/64"),
        (1, "2001:db8:1:2:ffff::9", "2001:db8:1:2::/64"),
        (1, "::ffff:203.0.113.5", "203.0.113.5"),
    ],
)
def test_client_ip(rf, settings, hops, forwarded, expected):
    settings.TRUSTED_PROXY_COUNT = hops
    headers = {} if forwarded is None else {"HTTP_X_FORWARDED_FOR": forwarded}
    assert client_ip(rf.get("/", REMOTE_ADDR="10.0.0.1", **headers)) == expected


def test_client_side_routes_serve_the_app(client, settings, tmp_path):
    """Refreshing /planner, or following a sign-in link to it, used to 404."""
    (tmp_path / "index.html").write_text("<div id=root></div>")
    settings.WHITENOISE_ROOT = str(tmp_path)
    for path in ("/planner", "/login"):
        r = client.get(path)
        assert r.status_code == 200 and b"id=root" in b"".join(r.streaming_content), path
    for path in ("/api/nope", "/assets/gone.js", "/static/gone"):
        assert client.get(path).status_code == 404, path
    settings.WHITENOISE_ROOT = None
    assert client.get("/planner").status_code == 404


def test_what_if_replans_and_checks_its_input(auth_client, student):
    path = "/api/plan/what-if"
    form = post(auth_client, path, {})
    assert form.status_code == 200, form.content
    assert form.json()["scenario"] is None
    assert post(auth_client, path, {"fail": "CS 124"}).json()["scenario"]["possible"]
    assert post(auth_client, path, {"max_credits": 2}).status_code == 400

    profile, _ = student
    profile.grad_term = ""
    profile.save()
    assert post(auth_client, path, {}).status_code == 400
