"""Regular crew: week-before emails, answers by link, opening unanswered spots, and other clubs' events."""
from datetime import date, timedelta

import pytest
from django.test import Client
from django.utils import timezone  # noqa: F401

from boats.models import Boat, Fleet
from crew import alerts, events_sync, season
from crew.models import CrewAlertBoat, BoatCrewInfo, BoatEvent, CrewAlert, CrewPosting, CrewRaceStatus, CrewSignup, OutsideEvent
from racing.models import Race

from .test_crew import call, client, sign_in, world  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def mail(settings, monkeypatch):
    settings.CREW_MAIL_FROM = "Crew <crew@example.org>"
    settings.PUBLIC_URL = "https://club.example.org/results"
    sent = []
    monkeypatch.setattr(alerts, "send_mail", lambda to, subject, body: sent.append((to, subject, body)) or True)
    monkeypatch.setattr(alerts, "notify_posting_later", lambda p: alerts.notify_posting(p.pk))
    return sent


def regular(boat, name="Ann"):
    return CrewSignup.objects.create(boat=boat, name=name, email=f"{name.lower()}@example.org", status="accepted")


def race_in(world, days):
    r = world["race"]
    r.date = date.today() + timedelta(days=days)
    r.save()
    r.series.entries.get_or_create(boat=world["mine"], defaults={"fleet": Fleet.objects.get_or_create(name="F")[0]})
    return r


def test_timeline_asks_nudges_then_releases_and_tells_the_skipper(world, mail):
    BoatCrewInfo.objects.create(boat=world["mine"], contact_email="skipper@example.org")
    race = race_in(world, 10)
    ann = regular(world["mine"])
    today = date.today()
    assert season.run_reminders(today)["asked"] == 0                                   # 10 days out: too early
    assert season.run_reminders(today + timedelta(days=3)) == {"asked": 1, "nudged": 0, "released": 0}   # 7 days out
    assert "Can you sail" in mail[-1][1] and "rsvp?s=" in mail[-1][2] and mail[-1][0] == "ann@example.org"
    assert season.run_reminders(today + timedelta(days=3))["asked"] == 0               # never asked twice
    assert season.run_reminders(today + timedelta(days=6)) == {"asked": 0, "nudged": 1, "released": 0}   # 4 days out
    assert season.run_reminders(today + timedelta(days=6))["nudged"] == 0
    assert season.run_reminders(today + timedelta(days=7)) == {"asked": 0, "nudged": 0, "released": 1}   # 3 days out
    row = CrewRaceStatus.objects.get(signup=ann, race=race)
    assert row.status == "out" and row.source == "timeout" and row.released
    post = CrewPosting.objects.get(boat=world["mine"], race=race)
    assert post.auto and post.spots == 1 and post.is_open
    assert any(to == "skipper@example.org" and "no answer" in body for to, _s, body in mail)
    assert season.run_reminders(today + timedelta(days=8))["released"] == 0
    assert CrewPosting.objects.get(pk=post.pk).spots == 1


def test_a_boat_added_inside_the_deadline_is_not_asked(world, mail):
    race_in(world, 2)
    regular(world["mine"])
    assert season.run_reminders(date.today()) == {"asked": 0, "nudged": 0, "released": 0}


def test_race_specific_crew_are_never_asked(world, mail):
    race = race_in(world, 5)
    CrewSignup.objects.create(boat=world["mine"], race=race, name="Cy", email="cy@example.org", status="accepted")
    assert season.run_reminders(date.today())["asked"] == 0


def test_nothing_is_sent_with_mail_off(world, settings):
    settings.CREW_MAIL_FROM = ""
    race_in(world, 5)
    regular(world["mine"])
    assert season.run_reminders(date.today()) == {"asked": 0, "nudged": 0, "released": 0}
    assert not CrewRaceStatus.objects.exists()


def rsvp_body(su, key, status=None, token=None):
    b = {"signup_id": su.id, "target": key, "token": token or season.rsvp_token(su.id, key)}
    if status:
        b["status"] = status
    return b


def test_saying_no_opens_the_spot_and_alerts_then_yes_takes_it_back(world, mail):
    race = race_in(world, 5)
    ann = regular(world["mine"])
    CrewAlertBoat.objects.create(alert=CrewAlert.objects.create(email="sub@example.org", confirmed=True, active=True), boat=world["mine"])
    key = f"race-{race.id}"
    c = client()
    info = call(c, "post", "/api/crew/rsvp", rsvp_body(ann, key))
    assert info.status_code == 200 and info.json()["boat"] == "Alba" and info.json()["status"] == "in"
    assert call(c, "post", "/api/crew/rsvp/answer", rsvp_body(ann, key, "out")).status_code == 200
    assert CrewPosting.objects.get(race=race, boat=world["mine"]).spots == 1
    assert any(to == "sub@example.org" and "needs crew" in subj for to, subj, _b in mail)
    assert call(c, "post", "/api/crew/rsvp/answer", rsvp_body(ann, key, "out")).status_code == 200
    assert CrewPosting.objects.get(race=race, boat=world["mine"]).spots == 1          # answering twice opens one spot
    assert call(c, "post", "/api/crew/rsvp/answer", rsvp_body(ann, key, "in")).status_code == 200
    assert not CrewPosting.objects.filter(race=race, boat=world["mine"]).exists()


def test_two_regulars_out_open_two_spots_and_a_filled_spot_stays(world, mail):
    race = race_in(world, 5)
    ann, bo = regular(world["mine"]), regular(world["mine"], "Bo")
    key, c = f"race-{race.id}", client()
    for su in (ann, bo):
        call(c, "post", "/api/crew/rsvp/answer", rsvp_body(su, key, "out"))
    post = CrewPosting.objects.get(race=race, boat=world["mine"])
    assert post.spots == 2
    CrewSignup.objects.create(boat=world["mine"], posting=post, race=race, name="New", email="n@example.org", status="accepted")
    call(c, "post", "/api/crew/rsvp/answer", rsvp_body(ann, key, "in"))
    assert CrewPosting.objects.get(pk=post.pk).spots == 1                             # one of two removed
    call(c, "post", "/api/crew/rsvp/answer", rsvp_body(bo, key, "in"))
    assert CrewPosting.objects.get(pk=post.pk).spots == 1                             # the other is now filled: kept


def test_bad_or_borrowed_rsvp_links_do_not_work(world, mail):
    race = race_in(world, 5)
    ann, bo = regular(world["mine"]), regular(world["mine"], "Bo")
    key, c = f"race-{race.id}", client()
    assert call(c, "post", "/api/crew/rsvp", rsvp_body(ann, key, token="wrong")).status_code == 404
    assert call(c, "post", "/api/crew/rsvp/answer", rsvp_body(bo, key, "out", token=season.rsvp_token(ann.id, key))).status_code == 404
    assert call(c, "post", "/api/crew/rsvp/answer", rsvp_body(ann, "race-99999", "out")).status_code == 404
    assert not CrewRaceStatus.objects.exists()


def test_a_pending_sailor_cannot_use_an_rsvp_link(world, mail):
    race = race_in(world, 5)
    su = CrewSignup.objects.create(boat=world["mine"], name="Pat", email="p@example.org", status="pending")
    assert call(client(), "post", "/api/crew/rsvp", rsvp_body(su, f"race-{race.id}")).status_code == 404


# ---- other clubs' events ---------------------------------------------------------------------------------------
def rows(*items):
    return [{"date": str(date.today() + timedelta(days=d)), "club": club, "title": title, "ours": ours}
            for d, club, title, ours in items]


def test_import_adds_other_clubs_events_skips_ours_and_switches_off_dropped_ones():
    out = events_sync.import_schedule(rows((20, "SBYC", "Hot Rum #2", False), (21, "AYC", "Wet Wednesday", True),
                                           (22, "VYC", "Laser Sundays", False)))
    assert out == {"added": 2, "updated": 0, "switched_off": 0}
    assert not OutsideEvent.objects.filter(club="AYC").exists()
    again = events_sync.import_schedule(rows((20, "SBYC", "Hot Rum #2", False)))
    assert again["added"] == 0 and again["switched_off"] == 1
    assert OutsideEvent.objects.get(club="VYC").active is False


def test_import_failure_changes_nothing(settings):
    settings.CLUB_WEBSITE = ""
    assert "error" in events_sync.import_schedule()
    assert OutsideEvent.objects.count() == 0


def test_only_the_committee_can_import(world, monkeypatch):
    monkeypatch.setattr(events_sync, "_fetch", lambda: rows((20, "SBYC", "Hot Rum #2", False)))
    assert call(sign_in("sam"), "post", "/api/manage/crew/events/import").status_code == 403
    assert call(client(), "post", "/api/manage/crew/events/import").status_code in (401, 403)
    assert call(sign_in("rc"), "post", "/api/manage/crew/events/import").status_code == 200
    assert OutsideEvent.objects.count() == 1


def test_skipper_enters_an_event_posts_an_opening_and_it_reaches_the_roster_and_alerts(world, mail):
    ev = OutsideEvent.objects.create(date=date.today() + timedelta(days=20), club="SBYC", title="Hot Rum #2",
                                     source_key="k1")
    CrewAlertBoat.objects.create(alert=CrewAlert.objects.create(email="sub@example.org", confirmed=True, active=True), boat=world["mine"])
    ann = regular(world["mine"])
    c = sign_in("sam")
    mine = world["mine"]
    assert call(c, "get", f"/api/crew/skipper/boats/{mine.id}/events").json()[0]["entered"] is False
    assert call(c, "post", f"/api/crew/skipper/boats/{mine.id}/events/{ev.id}", {"entered": True}).status_code == 200
    assert BoatEvent.objects.filter(boat=mine, event=ev).exists()
    r = call(c, "post", f"/api/crew/skipper/boats/{mine.id}/postings", {"event_id": ev.id, "role": "Bow", "spots": 1})
    assert r.status_code == 200 and r.json()["race"].startswith("SBYC: Hot Rum #2")
    assert any(to == "sub@example.org" and "Hot Rum #2" in subj for to, subj, _b in mail)
    roster = call(c, "get", f"/api/crew/skipper/boats/{mine.id}/roster").json()
    row = next(x for x in roster["races"] if x["key"] == f"event-{ev.id}")
    assert row["kind"] == "event" and row["in_count"] == 1 and row["openings"][0]["role"] == "Bow"
    assert call(c, "post", f"/api/crew/skipper/signups/{ann.id}/targets/event-{ev.id}", {"status": "out"}).status_code == 200
    assert call(c, "post", f"/api/crew/skipper/boats/{mine.id}/events/{ev.id}", {"entered": False}).status_code == 200


def test_events_appear_on_the_public_board_and_can_be_signed_up_for(world):
    ev = OutsideEvent.objects.create(date=date.today() + timedelta(days=20), club="SBYC", title="Hot Rum #2",
                                     source_key="k1")
    post = CrewPosting.objects.create(boat=world["mine"], event=ev, role="Bow", spots=1)
    c = client()
    board = c.get("/api/crew/board").json()
    assert board["boats"][0]["postings"][0]["event_id"] == ev.id
    assert "SBYC" in board["boats"][0]["postings"][0]["race"]
    assert any(e["id"] == ev.id for e in c.get("/api/crew/options").json()["events"])
    r = call(c, "post", "/api/crew/signups", {"name": "Casey", "email": "casey@example.org", "posting_id": post.id, "acknowledged": True})
    assert r.status_code == 200
    assert CrewSignup.objects.get().event_id == ev.id
    ev.active = False
    ev.save()
    assert c.get("/api/crew/board").json()["boats"] == []
