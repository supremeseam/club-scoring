"""Digests: one email a day or week, only when something is new; followed boats are immediate and left out."""
from datetime import date, datetime, timedelta

import pytest

from boats.models import Boat
from crew import alerts
from crew.models import CrewAlert, CrewAlertBoat, CrewAlertSent, CrewPosting, CrewSignup
from racing.models import Race

from .test_crew import call, client, sign_in, world  # noqa: F401

pytestmark = pytest.mark.django_db
MORNING = datetime.combine(date.today(), datetime.min.time()).replace(hour=8)


@pytest.fixture
def mail(settings, monkeypatch):
    settings.CREW_MAIL_FROM = "Crew <crew@example.org>"
    settings.PUBLIC_URL = "https://club.example.org/results"
    sent = []
    monkeypatch.setattr(alerts, "send_mail", lambda to, subject, body: sent.append((to, subject, body)) or True)
    monkeypatch.setattr(alerts, "notify_posting_later", lambda p: alerts.notify_posting(p.pk))
    monkeypatch.setattr(alerts, "notify_postings_later", lambda ps: alerts.notify_postings([p.pk for p in ps]))
    return sent


def sub(email="sub@example.org", frequency="daily", last=None, follows=()):
    a = CrewAlert.objects.create(email=email, name="Sam", confirmed=True, active=True, frequency=frequency,
                                 last_digest_at=last or MORNING - timedelta(days=10))
    for b in follows:
        CrewAlertBoat.objects.create(alert=a, boat=b)
    return a


def opening(boat, race, spots=2, role="Trimmer"):
    return CrewPosting.objects.create(boat=boat, race=race, role=role, spots=spots)


def test_unfollowed_boats_get_no_immediate_email_but_are_in_the_digest(world, mail):
    a = sub()
    opening(world["mine"], world["race"])
    assert alerts.notify_posting(CrewPosting.objects.get().pk) == 0 and mail == []
    assert alerts.send_digests(MORNING) == 1
    to, subject, body = mail[0]
    assert to == "sub@example.org" and "1 boat need" in subject
    assert "Alba" in body and "2 spots (Trimmer)" in body and "manage=" in body and "unsubscribe=" in body
    assert "Sam Skipper" not in body


def test_followed_boats_are_immediate_and_left_out_of_the_digest(world, mail):
    a = sub(follows=[world["mine"]])
    other_race = Race.objects.create(series=world["race"].series, number=2, date=world["race"].date)
    first = opening(world["mine"], world["race"])
    alerts.notify_posting(first.pk)
    assert len(mail) == 1 and "Alba needs crew" in mail[0][1]                    # immediate
    opening(world["other"], other_race, role="Bow")
    assert alerts.send_digests(MORNING) == 1
    digest = mail[-1][2]
    assert "Brisa" in digest and "Alba" not in digest


def test_a_digest_goes_only_when_something_is_new_and_marks_what_it_listed(world, mail):
    a = sub()
    opening(world["mine"], world["race"])
    assert alerts.send_digests(MORNING) == 1
    a.refresh_from_db()
    assert a.last_digest_at == MORNING
    assert alerts.send_digests(MORNING + timedelta(days=1)) == 0                    # same openings: nothing new
    other_race = Race.objects.create(series=world["race"].series, number=2, date=world["race"].date)
    opening(world["other"], other_race)
    assert alerts.send_digests(MORNING + timedelta(days=1)) == 1
    body = mail[-1][2]
    assert "Alba" in body and "Brisa" in body                                          # the whole current picture


def test_daily_weekly_and_time_of_day(world, mail):
    daily = sub("d@example.org", "daily", last=MORNING - timedelta(days=1))
    weekly = sub("w@example.org", "weekly", last=MORNING - timedelta(days=6))
    opening(world["mine"], world["race"])
    assert alerts.send_digests(MORNING.replace(hour=6)) == 0                           # too early in the day
    assert alerts.send_digests(MORNING) == 1 and mail[-1][0] == "d@example.org"        # weekly still waiting
    assert alerts.send_digests(MORNING + timedelta(days=1)) == 1 and mail[-1][0] == "w@example.org"


def test_races_the_sailor_signed_up_for_and_full_or_closed_openings_are_left_out(world, mail):
    a = sub()
    second = Race.objects.create(series=world["race"].series, number=2, date=world["race"].date)
    third = Race.objects.create(series=world["race"].series, number=3, date=world["race"].date)
    opening(world["mine"], world["race"], role="TakenByMe")
    CrewSignup.objects.create(race=world["race"], name="Sam", email="sub@example.org", status="pending")
    full = opening(world["mine"], second, spots=1, role="Full")
    CrewSignup.objects.create(boat=world["mine"], posting=full, race=second, name="Z", email="z@example.org", status="accepted")
    closed = opening(world["mine"], third, role="Closed")
    CrewPosting.objects.filter(pk=closed.pk).update(is_open=False)
    assert alerts.send_digests(MORNING) == 0 and mail == []


def test_nothing_without_mail_and_no_double_send_after_failure(world, settings, monkeypatch):
    a = sub()
    opening(world["mine"], world["race"])
    settings.CREW_MAIL_FROM = ""
    assert alerts.send_digests(MORNING) == 0
    settings.CREW_MAIL_FROM = "Crew <crew@example.org>"
    monkeypatch.setattr(alerts, "send_mail", lambda *a, **k: False)
    assert alerts.send_digests(MORNING) == 0
    assert not CrewAlertSent.objects.exists()                                           # a failed send is retried next hour


def test_signup_stores_choices_and_waits_for_confirmation(world, mail):
    c = client()
    body = {"email": "new@example.org", "name": "New", "frequency": "weekly", "boat_ids": [world["mine"].id]}
    assert call(c, "post", "/api/crew/alerts", body).status_code == 200
    a = CrewAlert.objects.get(email="new@example.org")
    assert (a.frequency, a.confirmed, list(a.boats.values_list("boat_id", flat=True))) == ("weekly", False, [world["mine"].id])
    assert "weekly" in mail[-1][2]
    r = call(c, "post", "/api/crew/alerts/confirm", {"email": "new@example.org", "token": alerts.token_for("confirm", "new@example.org")})
    assert r.status_code == 200
    a.refresh_from_db()
    assert a.confirmed and a.last_digest_at is not None


def test_asking_again_while_subscribed_changes_nothing_and_mails_a_settings_link(world, mail):
    sub("old@example.org", "daily")
    c = client()
    call(c, "post", "/api/crew/alerts", {"email": "old@example.org", "frequency": "weekly", "boat_ids": [world["mine"].id]})
    a = CrewAlert.objects.get(email="old@example.org")
    assert a.frequency == "daily" and a.boats.count() == 0                               # a stranger cannot change it
    assert mail[-1][0] == "old@example.org" and "manage=" in mail[-1][2]


def test_settings_page_needs_the_mailed_link_and_saves_choices(world, mail):
    sub("old@example.org", "daily")
    c = client()
    good = {"email": "old@example.org", "token": alerts.token_for("manage", "old@example.org")}
    assert call(c, "post", "/api/crew/alerts/prefs", {**good, "token": "bad"}).status_code == 404
    assert call(c, "post", "/api/crew/alerts/prefs", {**good, "token": alerts.token_for("unsubscribe", "old@example.org")}).status_code == 404
    info = call(c, "post", "/api/crew/alerts/prefs", good).json()
    assert info["frequency"] == "daily" and info["boat_ids"] == [] and any(b["id"] == world["mine"].id for b in info["boats"])
    save = call(c, "post", "/api/crew/alerts/prefs/save", {**good, "frequency": "weekly", "boat_ids": [world["mine"].id, 99999]})
    assert save.status_code == 200
    a = CrewAlert.objects.get(email="old@example.org")
    assert a.frequency == "weekly" and list(a.boats.values_list("boat_id", flat=True)) == [world["mine"].id]
    call(c, "post", "/api/crew/alerts/prefs/save", {**good, "frequency": "weekly", "boat_ids": []})
    assert a.boats.count() == 0
