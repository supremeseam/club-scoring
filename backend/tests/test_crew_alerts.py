"""Crew alerts: confirmed opt-in, one email per posting, nobody already signed up, never contact details."""
from datetime import datetime, timedelta

import pytest

from crew import alerts
from crew.models import CrewAlert, CrewSignup

from .test_crew import call, client, sign_in, signup, world  # noqa: F401  (world is a fixture)

pytestmark = pytest.mark.django_db


@pytest.fixture
def mail(settings, monkeypatch):
    settings.CREW_MAIL_FROM = "Crew <crew@example.org>"
    settings.PUBLIC_URL = "https://club.example.org/results"
    sent = []
    monkeypatch.setattr(alerts, "send_mail", lambda to, subject, body: sent.append((to, subject, body)) or True)
    # the background thread is replaced by a direct call so the test can look at the result
    monkeypatch.setattr(alerts, "notify_posting_later", lambda p: alerts.notify_posting(p.pk) if p.race_id and p.is_open else None)
    return sent


def subscribe(email="casey@example.org", confirm=True, boat_ids=(), frequency="daily"):
    c = client()
    body = {"email": email, "name": "Casey", "frequency": frequency, "boat_ids": list(boat_ids)}
    assert call(c, "post", "/api/crew/alerts", body).status_code == 200
    if confirm:
        r = call(c, "post", "/api/crew/alerts/confirm", {"email": email, "token": alerts.token_for("confirm", email)})
        assert r.status_code == 200


def post_opening(world, **kw):
    c = sign_in("sam")
    body = {"race_id": world["race"].id, "role": "Trimmer", "spots": 2, "notes": "Friendly boat", **kw}
    r = call(c, "post", f"/api/crew/skipper/boats/{world['mine'].id}/postings", body)
    assert r.status_code == 200, r.content
    return r.json()


def test_nothing_is_sent_until_the_address_confirms(world, mail):
    subscribe(confirm=False, boat_ids=[world["mine"].id])
    assert mail and "confirm=" in mail[0][2] and mail[0][1] == "Confirm crew alerts"
    mail.clear()
    post_opening(world)
    assert mail == []                                    # unconfirmed: no alert


def test_confirmed_sailor_gets_one_alert_without_contact_details(world, mail):
    subscribe(boat_ids=[world["mine"].id])
    mail.clear()
    p = post_opening(world)
    assert len(mail) == 1
    to, subject, body = mail[0]
    assert to == "casey@example.org" and "Alba needs crew" in subject
    assert "Trimmer" in body and "https://club.example.org/results/crew" in body and "unsubscribe=" in body
    assert "Sam Skipper" not in body and "@" not in body.replace("casey@example.org", "")
    # editing wording does not email again; neither does a second run
    c = sign_in("sam")
    call(c, "put", f"/api/crew/skipper/postings/{p['id']}", {"race_id": world["race"].id, "role": "Bow", "spots": 1})
    alerts.notify_posting(p["id"])
    assert len(mail) == 1


def test_sailor_already_signed_up_for_the_race_is_skipped(world, mail):
    subscribe(boat_ids=[world["mine"].id])
    signup(client(), boat_id=world["other"].id, race_id=world["race"].id)
    mail.clear()
    post_opening(world)
    assert mail == []


def test_withdrawn_signup_does_not_block_the_alert(world, mail):
    subscribe(boat_ids=[world["mine"].id])
    signup(client(), boat_id=world["other"].id, race_id=world["race"].id)
    CrewSignup.objects.update(status="withdrawn")
    mail.clear()
    post_opening(world)
    assert len(mail) == 1


def test_posting_without_a_race_sends_nothing(world, mail):
    subscribe(boat_ids=[world["mine"].id])
    mail.clear()
    c = sign_in("sam")
    call(c, "post", f"/api/crew/skipper/boats/{world['mine'].id}/postings", {"role": "Any", "spots": 1})
    assert mail == []


def test_unsubscribe_needs_the_right_token_and_stops_alerts(world, mail):
    subscribe(boat_ids=[world["mine"].id])
    c = client()
    assert call(c, "post", "/api/crew/alerts/unsubscribe", {"email": "casey@example.org", "token": "wrong"}).status_code == 404
    ok = call(c, "post", "/api/crew/alerts/unsubscribe",
              {"email": "casey@example.org", "token": alerts.token_for("unsubscribe", "casey@example.org")})
    assert ok.status_code == 200
    mail.clear()
    post_opening(world)
    assert mail == []


def test_confirm_link_cannot_be_used_to_unsubscribe_or_for_another_address(world, mail):
    subscribe(confirm=False, boat_ids=[world["mine"].id])
    c = client()
    bad = {"email": "casey@example.org", "token": alerts.token_for("confirm", "casey@example.org")}
    assert call(c, "post", "/api/crew/alerts/unsubscribe", bad).status_code == 404
    other = {"email": "someone@example.org", "token": alerts.token_for("confirm", "casey@example.org")}
    assert call(c, "post", "/api/crew/alerts/confirm", other).status_code == 404
    assert not CrewAlert.objects.get(email="casey@example.org").confirmed


def test_off_without_mail_settings_and_form_hidden(world, settings):
    settings.CREW_MAIL_FROM = ""
    c = client()
    assert c.get("/api/crew/options").json()["alerts_enabled"] is False
    assert call(c, "post", "/api/crew/alerts", {"email": "casey@example.org"}).status_code == 503
    post_opening(world)                                   # posting still works with alerts off


def test_honeypot_and_rate_limit(world, mail):
    c = client()
    call(c, "post", "/api/crew/alerts", {"email": "bot@example.org", "website": "http://spam"})
    assert not CrewAlert.objects.exists()
    codes = [call(c, "post", "/api/crew/alerts", {"email": f"p{i}@example.org"}).status_code for i in range(7)]
    assert codes[-1] == 429


def test_alerts_start_again_only_from_the_mailbox(world, mail):
    subscribe(boat_ids=[world["mine"].id])
    call(client(), "post", "/api/crew/alerts/unsubscribe", {"email": "casey@example.org", "token": alerts.token_for("unsubscribe", "casey@example.org")})
    mail.clear()
    body = {"email": "casey@example.org", "name": "Someone Else", "frequency": "daily", "boat_ids": [world["mine"].id]}
    assert call(client(), "post", "/api/crew/alerts", body).status_code == 200
    assert [m[1] for m in mail] == ["Confirm crew alerts"] and "Someone Else" not in mail[0][2]
    post_opening(world)
    assert alerts.send_digests(datetime.now().replace(hour=9) + timedelta(days=8)) == 0 and len(mail) == 1
    assert call(client(), "post", "/api/crew/alerts/confirm", {"email": "casey@example.org", "token": alerts.token_for("confirm", "casey@example.org")}).status_code == 200
    assert CrewAlert.objects.get().name == "Casey"
    post_opening(world, role="Bow")
    assert len(mail) == 2 and "needs crew" in mail[1][1]


def test_a_first_confirmation_repeats_nothing_from_the_form(world, mail):
    call(client(), "post", "/api/crew/alerts", {"email": "new@example.org", "name": "Typed By Anyone", "boat_ids": []})
    assert len(mail) == 1 and "Typed By Anyone" not in mail[0][2]
