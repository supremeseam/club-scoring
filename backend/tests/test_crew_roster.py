"""Skipper crew roster: regular crew, per-race in/out, openings, and only your own boat."""
import pytest

from crew.models import CrewPosting, CrewSignup
from racing.models import Race, SeriesEntry
from boats.models import Fleet

from .test_crew import call, sign_in, world  # noqa: F401

pytestmark = pytest.mark.django_db


def accepted(boat, name, race=None, posting=None, email=None):
    return CrewSignup.objects.create(boat=boat, race=race, posting=posting, name=name, status="accepted",
                                     email=email or f"{name.lower()}@example.org")


def roster(c, boat):
    r = call(c, "get", f"/api/crew/skipper/boats/{boat.id}/roster")
    assert r.status_code == 200, r.content
    return r.json()


def test_regular_crew_default_to_in_and_can_be_marked_out_for_one_race(world):
    race2 = Race.objects.create(series=world["race"].series, number=2, date=world["race"].date.replace(year=world["race"].date.year) )
    a, b = accepted(world["mine"], "Ann"), accepted(world["mine"], "Bo")
    world["race"].series.entries.create(boat=world["mine"], fleet=Fleet.objects.create(name="F"))
    c = sign_in("sam")
    data = roster(c, world["mine"])
    assert {x["name"] for x in data["crew"]} == {"Ann", "Bo"}
    assert [r["in_count"] for r in data["races"]] == [2, 2]
    assert call(c, "post", f"/api/crew/skipper/signups/{a.id}/targets/race-{world['race'].id}", {"status": "out"}).status_code == 200
    data = roster(c, world["mine"])
    first = next(r for r in data["races"] if r["key"] == f"race-{world['race'].id}")
    second = next(r for r in data["races"] if r["key"] == f"race-{race2.id}")
    assert first["in_count"] == 1 and second["in_count"] == 2
    assert {x["signup_id"]: x["status"] for x in first["crew"]}[a.id] == "out"
    call(c, "post", f"/api/crew/skipper/signups/{a.id}/targets/race-{world['race'].id}", {"status": "in"})
    assert next(r for r in roster(c, world["mine"])["races"] if r["key"] == f"race-{world['race'].id}")["in_count"] == 2


def test_race_specific_crew_only_on_their_race_and_openings_show_filled(world):
    later = Race.objects.create(series=world["race"].series, number=2, date=world["race"].date)
    posting = CrewPosting.objects.create(boat=world["mine"], race=world["race"], role="Trimmer", spots=2)
    accepted(world["mine"], "Cy", race=world["race"], posting=posting)
    c = sign_in("sam")
    data = roster(c, world["mine"])
    race = next(r for r in data["races"] if r["key"] == f"race-{world['race'].id}")
    assert [x["status"] for x in race["crew"]] == ["in"] and race["openings"] == [
        {"id": posting.id, "role": "Trimmer", "spots": 2, "filled": 1, "auto": False}]
    assert [x["kind"] for x in data["crew"]] == ["race"]
    # cannot mark them for a different race
    su = CrewSignup.objects.get()
    assert call(c, "post", f"/api/crew/skipper/signups/{su.id}/targets/race-{later.id}", {"status": "out"}).status_code == 422


def test_only_the_boats_own_skipper_sees_or_changes_the_roster(world):
    a = accepted(world["mine"], "Ann")
    olly = sign_in("olly")
    assert call(olly, "get", f"/api/crew/skipper/boats/{world['mine'].id}/roster").status_code == 404
    assert call(olly, "post", f"/api/crew/skipper/signups/{a.id}/targets/race-{world['race'].id}", {"status": "out"}).status_code == 404
    assert call(sign_in("rc"), "get", f"/api/crew/skipper/boats/{world['mine'].id}/roster").status_code in (403, 404)
    from django.test import Client
    assert Client().get(f"/api/crew/skipper/boats/{world['mine'].id}/roster").status_code in (401, 403)


def test_pending_and_declined_sailors_are_not_on_the_roster(world):
    CrewSignup.objects.create(boat=world["mine"], name="Pat", email="p@example.org", status="pending")
    CrewSignup.objects.create(boat=world["mine"], name="Dee", email="d@example.org", status="declined")
    assert roster(sign_in("sam"), world["mine"])["crew"] == []
