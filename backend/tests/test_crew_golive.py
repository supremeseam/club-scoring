"""What a sailor and a skipper are told, and races that are already over."""
from datetime import date, timedelta

import pytest
from django.contrib.auth.models import User

from crew import api
from crew.models import BoatCrewInfo, CrewPosting, CrewSignup

from .test_crew import call, client, sign_in, signup, world  # noqa: F401
from .test_crew_season import mail  # noqa: F401

pytestmark = pytest.mark.django_db


def test_a_past_race_is_not_offered_or_accepted(world):
    race = world["race"]
    post = CrewPosting.objects.create(boat=world["mine"], race=race)
    race.date = date.today()
    race.save()
    board = client().get("/api/crew/board").json()
    assert board["races"] and board["boats"]                                  # race day itself still counts
    race.date = date.today() - timedelta(days=1)
    race.save()
    c = client()
    board = c.get("/api/crew/board").json()
    assert board["races"] == [] and board["boats"] == []
    assert c.get("/api/crew/options").json()["races"] == []
    assert signup(c, race_id=race.id).status_code == 404
    assert signup(c, posting_id=post.id).status_code == 409
    assert CrewSignup.objects.count() == 0


def test_skipper_and_sailor_are_emailed(world, mail):
    BoatCrewInfo.objects.create(boat=world["mine"], contact_name="Sam", contact_email="sam@example.org", contact_preference="email")
    c = client()
    pk = signup(c, boat_id=world["mine"].id).json()["id"]
    to, _subject, body = mail[-1]
    assert to == "sam@example.org" and "Casey" not in body and "casey@" not in body and "555" not in body
    sam = sign_in("sam")
    url = f"/api/crew/skipper/signups/{pk}/respond"
    call(sam, "post", url, {"status": "accepted"})
    assert mail[-1][0] == "casey@example.org" and "sam@example.org" in mail[-1][2]
    count = len(mail)
    call(sam, "post", url, {"status": "accepted"})
    assert len(mail) == count                                                # the same answer twice: one email
    call(sam, "post", url, {"status": "declined"})
    assert mail[-1][0] == "casey@example.org" and "cannot take you" in mail[-1][1]


def test_skipper_hears_when_accepted_crew_withdraw(world, mail):
    BoatCrewInfo.objects.create(boat=world["mine"], contact_email="sam@example.org")
    c = client()
    tok = signup(c, boat_id=world["mine"].id).json()["token"]
    CrewSignup.objects.update(status="accepted")
    call(c, "post", "/api/crew/signups/withdraw", {"token": tok})
    assert mail[-1][0] == "sam@example.org" and "withdrawn" in mail[-1][1]
    count = len(mail)
    call(c, "post", "/api/crew/signups/withdraw", {"token": tok})
    assert len(mail) == count


def test_a_skipper_can_crew_elsewhere_and_sees_only_their_own(world):
    User.objects.filter(username="sam").update(email="sam@example.org")
    signup(client(), boat_id=world["other"].id)
    sam = sign_in("sam")
    assert signup(sam, boat_id=world["other"].id, email="sam@example.org").status_code == 200
    rows = call(sam, "get", "/api/crew/my/signups").json()
    assert [r["boat"] for r in rows] == ["Brisa"]


def test_signed_in_people_do_not_share_one_limit(world):
    sam, olly = sign_in("sam"), sign_in("olly")
    for i in range(6):
        assert signup(sam, boat_id=world["other"].id, email=f"p{i}@example.org").status_code == 200
    assert signup(sam, boat_id=world["other"].id, email="late@example.org").status_code == 429
    assert signup(olly, boat_id=world["mine"].id, email="olly@example.org").status_code == 200


def test_making_accounts_one_after_another_does_not_lift_the_limits(world):
    c = client()
    codes = []
    for i in range(4):
        r = call(c, "post", "/api/crew/register", {"username": f"chain{i}", "name": "Chain", "email": f"chain{i}@example.org",
                                                   "password": "a-long-made-up-pass-42"})
        codes.append(r.status_code)
        c.csrf = c.cookies["csrftoken"].value
    assert codes == [200, 200, 200, 429]


def test_one_address_has_a_ceiling_across_accounts(world, monkeypatch):
    monkeypatch.setitem(api.LIMITS, "signup_addr", 2)
    sam, olly = sign_in("sam"), sign_in("olly")
    assert signup(sam, boat_id=world["other"].id, email="a@example.org").status_code == 200
    assert signup(olly, boat_id=world["other"].id, email="b@example.org").status_code == 200
    assert signup(olly, boat_id=world["other"].id, email="c@example.org").status_code == 429


def test_a_withdrawn_request_cannot_be_answered(world, mail):
    c = client()
    r = signup(c, boat_id=world["mine"].id).json()
    call(c, "post", "/api/crew/signups/withdraw", {"token": r["token"]})
    sam, count = sign_in("sam"), len(mail)
    for answer in ("accepted", "declined"):
        assert call(sam, "post", f"/api/crew/skipper/signups/{r['id']}/respond", {"status": answer}).status_code == 409
    assert CrewSignup.objects.get().status == "withdrawn" and len(mail) == count
