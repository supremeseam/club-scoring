"""Crew board life cycles: what a skipper closes stays closed, nobody's place is lost, each person takes one place, and
an offer that reaches no skipper is followed up."""
from datetime import date, timedelta

import pytest
from django.core.management import call_command

from boats.models import Boat, Fleet
from crew import alerts, season
from crew.models import BoatCrewInfo, CrewAlert, CrewAlertBoat, CrewPosting, CrewSignup, OutsideEvent
from racing.models import Race, Series

from .test_crew import call, client, make_user, sign_in, signup, world  # noqa: F401
from .test_crew_series import mail  # noqa: F401

pytestmark = pytest.mark.django_db


def enter(world, size=None):
    world["race"].series.entries.get_or_create(boat=world["mine"], defaults={"fleet": Fleet.objects.get_or_create(name="F")[0]})
    if size:
        BoatCrewInfo.objects.update_or_create(boat=world["mine"], defaults={"crew_size": size, "contact_email": "sam@example.org"})


def follow(boat):
    CrewAlertBoat.objects.create(alert=CrewAlert.objects.create(email="fan@example.org", confirmed=True), boat=boat)


def outside(days=20, key="k1"):
    return OutsideEvent.objects.create(date=date.today() + timedelta(days=days), title="Island Race", source_key=key)


def post(c, boat, **body):
    r = call(c, "post", f"/api/crew/skipper/boats/{boat.id}/postings", body)
    assert r.status_code == 200, r.content
    return r.json()


def edit(c, p, **changes):
    body = {"race_id": p.race_id, "event_id": p.event_id, "role": p.role, "spots": p.spots, "notes": p.notes, "is_open": p.is_open}
    return call(c, "put", f"/api/crew/skipper/postings/{p.id}", {**body, **changes})


def delete(c, pk):
    """As the page does: with the "rev" it is showing."""
    shown = [p for b in call(c, "get", "/api/crew/skipper/overview").json()["boats"] for p in b["postings"]]
    return call(c, "delete", f"/api/crew/skipper/postings/{pk}?rev={next(p['rev'] for p in shown if p['id'] == pk)}")


def respond(c, pk, status="accepted", **more):
    return call(c, "post", f"/api/crew/skipper/signups/{pk}/respond", {"status": status, **more})


def board_spots():
    return {p["role"]: p["spots"] for b in client().get("/api/crew/board").json()["boats"] for p in b["postings"]}


def to(mail, address):
    return [m for m in mail if m[0] == address]


# ---- automatic openings: the skipper's choice sticks -------------------------------------------------------------
@pytest.mark.parametrize("how", ["close", "delete"])
def test_an_automatic_opening_the_skipper_stopped_stays_stopped(world, mail, how):
    enter(world, size=4)
    follow(world["mine"])
    season.run_reminders()
    p, sam = CrewPosting.objects.get(), sign_in("sam")
    assert p.auto and len(to(mail, "fan@example.org")) == 1
    if how == "close":
        assert edit(sam, p, is_open=False).status_code == 200
    else:
        assert delete(sam, p.id).status_code == 200
    regular = CrewSignup.objects.create(boat=world["mine"], name="Ann", email="ann@example.org", status="accepted")
    season.run_reminders()
    season.answer(regular, season.Target("race", world["race"]), "out", "crew")
    season.run_reminders()
    assert board_spots() == {} and len(to(mail, "fan@example.org")) == 1
    assert CrewPosting.objects.count() == 1
    shown = call(sam, "get", "/api/crew/skipper/overview").json()["boats"][0]["postings"]
    assert len(shown) == (1 if how == "close" else 0)
    if how == "close":                                                             # until they open it again
        p.refresh_from_db()
        assert edit(sam, p, is_open=True).status_code == 200
        season.run_reminders()
        assert board_spots() == {"Crew": 3}


def test_an_automatic_opening_keeps_the_skippers_words_and_number(world, mail):
    enter(world, size=4)
    season.run_reminders()
    sam, p = sign_in("sam"), CrewPosting.objects.get()
    assert edit(sam, p, notes="Bow only please").status_code == 200
    CrewSignup.objects.create(boat=world["mine"], name="Ann", email="ann@example.org", status="accepted")
    season.run_reminders()
    p.refresh_from_db()
    assert (p.notes, p.spots) == ("Bow only please", 2)                            # wording kept, number still follows
    assert edit(sam, p, spots=1).status_code == 200
    season.run_reminders()
    assert board_spots() == {"Crew": 1}
    key = f"race-{world['race'].id}"                                               # saying how many to take undoes that
    call(sam, "post", f"/api/crew/skipper/boats/{world['mine'].id}/targets/{key}/size", {"size": 6})
    assert board_spots() == {"Crew": 4}


def test_a_full_automatic_opening_can_be_reworded(world, mail):
    enter(world, size=2)
    season.run_reminders()
    CrewSignup.objects.create(boat=world["mine"], name="Ann", email="ann@example.org", status="accepted")
    season.run_reminders()
    sam, p = sign_in("sam"), CrewPosting.objects.get()
    assert (p.spots, p.is_open) == (0, False)
    assert edit(sam, p, notes="Light crew please").status_code == 200
    p.refresh_from_db()
    assert p.notes == "Light crew please" and not p.own_spots and not p.closed_by_skipper
    assert call(sam, "post", f"/api/crew/skipper/boats/{world['mine'].id}/postings", {"spots": 0}).status_code == 422


def test_an_opening_posted_by_hand_counts_within_the_crew_size(world, mail):
    enter(world, size=4)
    season.run_reminders()
    sam, race = sign_in("sam"), world["race"]
    bow = post(sam, world["mine"], race_id=race.id, role="Bow", spots=1)
    assert board_spots() == {"Bow": 1, "Crew": 2}
    pk = signup(client(), posting_id=bow["id"]).json()["id"]
    respond(sam, pk)
    assert board_spots() == {"Crew": 2}
    assert delete(sam, bow['id']).status_code == 200
    assert board_spots() == {"Crew": 2}                                            # the bow is still aboard
    post(sam, world["mine"], race_id=race.id, role="Trim", spots=3)
    assert board_spots() == {"Trim": 2}                                            # 3 places, and the bow has one
    assert not CrewPosting.objects.get(auto=True).is_open


# ---- deleting an opening keeps the people ------------------------------------------------------------------------
@pytest.mark.parametrize("who", ["sam", "rc"])
def test_deleting_an_opening_keeps_accepted_crew_and_tells_those_waiting(world, mail, who):
    sam = sign_in("sam")
    p = post(sam, world["mine"], race_id=world["race"].id, role="Bow", spots=2)
    yes = signup(client(), posting_id=p["id"], email="yes@example.org").json()["id"]
    wait = signup(client(), posting_id=p["id"], email="wait@example.org").json()["id"]
    respond(sam, yes)
    mail.clear()
    url = (f"/api/crew/skipper/postings/{p['id']}" if who == "sam" else f"/api/manage/crew/postings/{p['id']}") + f"?rev={p['rev']}"
    assert call(sign_in(who), "delete", url).status_code == 200
    kept = CrewSignup.objects.get(pk=yes)
    assert (kept.status, kept.race, kept.posting.role) == ("accepted", world["race"], "Bow")
    assert CrewSignup.objects.get(pk=wait).status == "declined"
    assert [m[0] for m in mail] == ["wait@example.org"] and "no longer available" in mail[0][2]
    roster = call(sam, "get", f"/api/crew/skipper/boats/{world['mine'].id}/roster").json()
    assert [c["signup_id"] for c in roster["crew"]] == [yes] and roster["races"][0]["openings"] == []
    assert board_spots() == {} and call(sign_in("rc"), "get", "/api/manage/crew/postings").json() == []
    assert call(sign_in(who), "delete", url).status_code == 404


def test_closing_an_opening_changes_nobody(world, mail):
    sam = sign_in("sam")
    p = post(sam, world["mine"], race_id=world["race"].id, spots=2)
    ids = [signup(client(), posting_id=p["id"], email=f"s{i}@example.org").json()["id"] for i in range(2)]
    respond(sam, ids[0])
    mail.clear()
    edit(sam, CrewPosting.objects.get(), is_open=False)
    assert [CrewSignup.objects.get(pk=i).status for i in ids] == ["accepted", "pending"] and mail == []


def test_a_regular_coming_back_does_not_erase_requests(world, mail):
    enter(world)
    ann, t = CrewSignup.objects.create(boat=world["mine"], name="Ann", email="ann@example.org", status="accepted"), season.Target("race", world["race"])
    season.answer(ann, t, "out", "crew")
    pk = signup(client(), posting_id=CrewPosting.objects.get().id).json()["id"]
    mail.clear()
    season.answer(ann, t, "in", "crew")
    assert CrewSignup.objects.get(pk=pk).status == "declined" and len(to(mail, "casey@example.org")) == 1
    assert board_spots() == {}
    season.answer(ann, t, "out", "crew")
    season.answer(ann, t, "out", "crew")
    assert board_spots() == {"Crew": 1}


# ---- spots --------------------------------------------------------------------------------------------------------
def test_a_full_opening_warns_the_skipper_and_refuses_late_requests(world, mail):
    sam = sign_in("sam")
    p = post(sam, world["mine"], race_id=world["race"].id, spots=1)
    first, second = (signup(client(), posting_id=p["id"], email=f"s{i}@example.org").json()["id"] for i in range(2))
    assert respond(sam, first).status_code == 200
    mail.clear()
    r = respond(sam, second)
    assert r.status_code == 409 and r.json()["code"] == "opening_full" and "no spot left" in r.json()["detail"]
    assert CrewSignup.objects.get(pk=second).status == "pending" and mail == []
    late = signup(client(), posting_id=p["id"], email="late@example.org")
    assert late.status_code == 409 and "just been filled" in late.json()["detail"]
    assert not CrewSignup.objects.filter(email="late@example.org").exists()
    assert respond(sam, second, over=True).status_code == 200                      # told, and wants them anyway
    assert len(to(mail, "s1@example.org")) == 1


def test_the_warning_covers_requests_made_without_picking_an_opening(world, mail):
    sam, race = sign_in("sam"), world["race"]
    post(sam, world["mine"], race_id=race.id, spots=1)
    a = signup(client(), boat_id=world["mine"].id, race_id=race.id, email="a@example.org").json()["id"]
    b = signup(client(), race_id=race.id, email="b@example.org").json()["id"]      # any boat
    assert respond(sam, a).status_code == 200
    assert respond(sam, b).status_code == 409 and CrewSignup.objects.get(pk=b).boat is None
    enter(world, size=2)
    c = signup(client(), boat_id=world["mine"].id, email="c@example.org").json()["id"]
    d = signup(client(), boat_id=world["mine"].id, email="d@example.org").json()["id"]
    assert respond(sam, c).status_code == 409                                      # "a" has the one place in that race
    assert respond(sam, c, over=True).status_code == 200 and respond(sam, d).status_code == 409   # the season crew is full too


def test_one_person_takes_one_spot(world, mail):
    sam, m, race = sign_in("sam"), world["mine"], world["race"]
    enter(world)
    p = post(sam, m, race_id=race.id, spots=3)
    one = signup(client(), posting_id=p["id"]).json()["id"]
    assert signup(client(), boat_id=m.id, race_id=race.id, email=" CASEY@example.org ").status_code == 409
    season_pk = signup(client(), boat_id=m.id).json()["id"]                         # the season is a different question
    assert respond(sam, one).status_code == respond(sam, season_pk).status_code == 200
    old = CrewSignup.objects.create(boat=m, race=race, name="Casey", email="Casey@example.org", status="pending")
    assert respond(sam, old.id).status_code == 409
    CrewSignup.objects.filter(pk=old.id).update(status="accepted")                 # as saved before this rule
    assert call(sam, "get", "/api/crew/skipper/overview").json()["boats"][0]["postings"][0]["filled"] == 1
    assert call(sam, "get", f"/api/crew/skipper/boats/{m.id}/roster").json()["races"][0]["in_count"] == 1
    assert board_spots() == {"": 2}
    call(sam, "put", f"/api/crew/skipper/boats/{m.id}/info", {"crew_size": 6})
    assert board_spots() == {"": 2, "Crew": 2}                                     # 6 - skipper - 3 posted by hand
    other = Race.objects.create(series=race.series, number=2, date=date.today() + timedelta(days=9))
    assert signup(client(), boat_id=m.id, race_id=other.id).status_code == 200     # another day is a new request


def test_a_withdrawn_or_declined_request_can_be_made_again(world):
    for status in ("withdrawn", "declined"):
        pk = signup(client(), boat_id=world["mine"].id, race_id=world["race"].id).json()["id"]
        CrewSignup.objects.filter(pk=pk).update(status=status)
    assert signup(client(), boat_id=world["mine"].id, race_id=world["race"].id).status_code == 200


def test_posting_twice_makes_one_opening(world, mail):
    follow(world["mine"])
    enter(world)
    sam, m, rid = sign_in("sam"), world["mine"], world["race"].id
    a, b = (post(sam, m, race_id=rid, role="Bow", spots=1) for _ in range(2))
    assert a["id"] == b["id"] and len(to(mail, "fan@example.org")) == 1
    post(sam, m, race_id=rid, role="Trim", spots=1)
    assert CrewPosting.objects.count() == 2                                         # a different role is a new opening
    for _ in range(2):
        post(sam, m, series_id=world["race"].series_id, role="Pit")
    assert CrewPosting.objects.filter(role="Pit").count() == 1


# ---- offers, and who sees them -------------------------------------------------------------------------------------
def test_an_offer_for_one_event_goes_to_skippers_with_an_opening_for_it(world):
    sam, olly, ev, later = sign_in("sam"), sign_in("olly"), outside(), outside(30, "k2")
    post(sam, world["mine"], race_id=world["race"].id)
    post(olly, world["other"], event_id=later.id)
    pk = signup(client(), event_id=ev.id).json()["id"]
    for c in (sam, olly):
        assert call(c, "get", "/api/crew/skipper/signups").json() == []
        assert respond(c, pk).status_code == 404
    post(olly, world["other"], event_id=ev.id)
    assert [x["id"] for x in call(olly, "get", "/api/crew/skipper/signups").json()] == [pk]
    assert call(sam, "get", "/api/crew/skipper/signups").json() == []


def test_only_a_boat_with_a_matching_opening_can_take_an_open_offer(world):
    from crew.models import BoatManager
    from django.contrib.auth.models import User
    BoatManager.objects.create(user=User.objects.get(username="sam"), boat=world["other"])
    sam, rid = sign_in("sam"), world["race"].id
    post(sam, world["mine"], race_id=rid)
    pk = signup(client(), race_id=rid).json()["id"]
    assert call(sam, "get", "/api/crew/skipper/signups").json()[0]["boat_ids"] == [world["mine"].id]
    assert respond(sam, pk, boat_id=world["other"].id).status_code == 422
    assert respond(sam, pk).status_code == 200 and CrewSignup.objects.get().boat == world["mine"]


def test_an_any_boat_offer_emails_the_skippers_it_fits(world, mail):
    BoatCrewInfo.objects.create(boat=world["mine"], contact_email="sam@example.org")
    BoatCrewInfo.objects.create(boat=world["other"], contact_email="olly@example.org")
    sam, olly, ev = sign_in("sam"), sign_in("olly"), outside()
    post(sam, world["mine"], race_id=world["race"].id)
    post(olly, world["other"], event_id=ev.id)
    for body, told in (({"race_id": world["race"].id}, ["sam@example.org"]), ({"event_id": ev.id}, ["olly@example.org"]),
                       ({}, ["olly@example.org", "sam@example.org"])):
        mail.clear()
        r = signup(client(), **body).json()
        assert sorted(m[0] for m in mail) == told and r["skipper_told"] and not r["will_email"]
        assert "casey" not in "".join(m[1] + m[2] for m in mail).lower()


def test_an_offer_that_reaches_nobody_is_followed_up_once(world, mail, settings):
    settings.CREW_COMMITTEE_EMAIL = "committee@example.org"
    BoatCrewInfo.objects.create(boat=world["mine"], contact_email="sam@example.org")
    r = signup(client(), race_id=world["race"].id).json()
    assert (r["skipper_told"], r["committee_told"], r["will_email"]) == (False, True, True)
    assert [m[0] for m in mail] == ["committee@example.org"] and "casey" not in (mail[0][1] + mail[0][2]).lower()
    mail.clear()
    sam, ev = sign_in("sam"), outside()
    post(sam, world["mine"], event_id=ev.id)
    assert season.tell_waiting_sailors() == 0                                       # not what they offered for
    full = post(sam, world["mine"], race_id=world["race"].id)
    taken = CrewSignup.objects.create(boat=world["mine"], race=world["race"], posting_id=full["id"], name="Ann", email="ann@example.org", status="accepted")
    assert season.tell_waiting_sailors() == 0                                       # no place left in it
    call(sam, "post", f"/api/crew/skipper/signups/{taken.id}/respond", {"status": "declined"})
    mail.clear()
    call_command("crew_cron")                                                       # the hourly job sends it
    call_command("crew_cron")
    assert len(to(mail, "casey@example.org")) == 1 and "Alba now has an opening" in to(mail, "casey@example.org")[0][2]
    assert len(to(mail, "sam@example.org")) == 1 and "casey" not in to(mail, "sam@example.org")[0][2].lower()


def test_the_follow_up_is_tried_again_when_mail_fails_and_stops_on_withdrawal(world, mail, monkeypatch):
    r = signup(client(), race_id=world["race"].id).json()
    post(sign_in("sam"), world["mine"], race_id=world["race"].id)
    monkeypatch.setattr(alerts, "send_mail", lambda *a: False)
    assert season.tell_waiting_sailors() == 0 and CrewSignup.objects.get().wants_opening
    call(client(), "post", "/api/crew/signups/withdraw", {"token": r["token"]})
    monkeypatch.setattr(alerts, "send_mail", lambda *a: True)
    assert season.tell_waiting_sailors() == 0


def test_a_boat_nobody_can_be_reached_for(world, mail, settings):
    ghost = Boat.objects.create(name="Ghost", sail_number="1", is_member=True)
    r = signup(client(), boat_id=ghost.id).json()
    assert (r["skipper_told"], r["committee_told"], r["will_email"]) == (False, False, True) and mail == []
    post(sign_in("sam"), world["mine"], race_id=world["race"].id)
    assert season.tell_waiting_sailors() == 0                                       # they asked for Ghost, not Alba
    make_user("gus", "skipper", [ghost])
    post(sign_in("gus"), ghost, race_id=world["race"].id)
    assert season.tell_waiting_sailors() == 1
    settings.CREW_MAIL_FROM = ""
    r = signup(client(), race_id=world["race"].id).json()
    assert not r["will_email"]                                                      # no promise the server cannot keep


# ---- pulling out, past races, moved openings, leaving, inactive boats ------------------------------------------------
def test_pulling_out_of_an_event_stops_recruiting_for_it(world, mail):
    sam, m, ev = sign_in("sam"), world["mine"], outside()
    url = f"/api/crew/skipper/boats/{m.id}/events/{ev.id}"
    call(sam, "put", f"/api/crew/skipper/boats/{m.id}/info", {"crew_size": 5})
    call(sam, "post", url, {"entered": True})
    respond(sam, signup(client(), boat_id=m.id, event_id=ev.id).json()["id"])
    assert board_spots() == {"Crew": 3}
    mail.clear()
    assert call(sam, "post", url, {"entered": False}).json()["notified"] == 1
    assert call(sam, "post", url, {"entered": False}).json()["notified"] == 0       # told once
    season.run_reminders()
    assert board_spots() == {} and CrewSignup.objects.get().status == "accepted"
    assert call(sam, "get", f"/api/crew/skipper/boats/{m.id}/events").json()[0]["entered"] is False
    assert signup(client(), boat_id=m.id, event_id=ev.id, email="new@example.org").status_code == 409
    call(sam, "post", url, {"entered": True})
    assert board_spots() == {"Crew": 3}
    call(sam, "post", url, {"entered": False})
    post(sam, m, event_id=ev.id, role="Bow")                                       # recruiting by hand means going after all
    assert "Bow" in board_spots() and call(sam, "get", f"/api/crew/skipper/boats/{m.id}/events").json()[0]["entered"] is True


@pytest.mark.parametrize("change", [{"date": date.today() - timedelta(days=1)}, {"status": "cancelled"}])
def test_requests_for_a_race_that_is_over_leave_the_list(world, mail, change):
    sam = sign_in("sam")
    pk = signup(client(), boat_id=world["mine"].id, race_id=world["race"].id).json()["id"]
    Race.objects.filter(pk=world["race"].pk).update(date=date.today())
    assert len(call(sam, "get", "/api/crew/skipper/signups").json()) == 1          # race day still counts
    Race.objects.filter(pk=world["race"].pk).update(**change)
    mail.clear()
    assert call(sam, "get", "/api/crew/skipper/signups").json() == []
    assert call(sam, "get", "/api/auth/me").json()["unseen_requests"] == 0
    assert respond(sam, pk).status_code == 409 and mail == []


def test_an_opening_with_accepted_crew_keeps_its_race(world, mail):
    sam = sign_in("sam")
    second = Race.objects.create(series=world["race"].series, number=2, date=date.today() + timedelta(days=10))
    p = post(sam, world["mine"], race_id=world["race"].id, role="Bow")
    pk = signup(client(), posting_id=p["id"]).json()["id"]
    assert edit(sam, CrewPosting.objects.get(), race_id=second.id).status_code == 200
    waiting = CrewSignup.objects.get(pk=pk)
    assert waiting.race == world["race"] and waiting.posting is None               # still about the race they asked for
    q = signup(client(), posting_id=p["id"], email="two@example.org").json()["id"]
    respond(sam, q)
    r = edit(sam, CrewPosting.objects.get(), race_id=world["race"].id)
    assert r.status_code == 409 and CrewPosting.objects.get().race == second
    assert edit(sam, CrewPosting.objects.get(), notes="Bring gloves").status_code == 200


def test_leaving_a_series_offers_the_sailor_for_that_series_only(world, mail):
    series = world["race"].series
    elsewhere = Race.objects.create(series=Series.objects.create(name="Sunday", season=2026, status="active"), number=1,
                                    date=date.today() + timedelta(days=5))
    u = make_user("casey", "crew")
    su = CrewSignup.objects.create(boat=world["mine"], series=series, user=u, name="Casey", email="casey@example.org", status="accepted")
    olly = sign_in("olly")
    post(olly, world["other"], race_id=elsewhere.id)
    assert call(sign_in("casey"), "post", f"/api/crew/my/signups/{su.id}/leave").status_code == 200
    assert call(olly, "get", "/api/crew/skipper/signups").json() == []
    assert {r["race_id"]: r["volunteers"] for r in client().get("/api/crew/board").json()["races"]} == {world["race"].id: 1, elsewhere.id: 0}
    post(olly, world["other"], race_id=world["race"].id)
    assert [x["id"] for x in call(olly, "get", "/api/crew/skipper/signups").json()] == [su.id]


def test_an_inactive_boat_leaves_the_board(world, mail):
    enter(world, size=4)
    follow(world["mine"])
    sam = sign_in("sam")
    p = post(sam, world["mine"], race_id=world["race"].id, role="Bow")
    Boat.objects.filter(pk=world["mine"].pk).update(active=False)
    mail.clear()
    season.run_reminders()
    assert board_spots() == {} and mail == [] and alerts.notify_posting(p["id"]) == 0
    assert signup(client(), posting_id=p["id"]).status_code == 404


# ---- found in review -------------------------------------------------------------------------------------------------
def test_deleting_a_filled_opening_leaves_the_others_open(world, mail):
    sam, m, rid = sign_in("sam"), world["mine"], world["race"].id
    bow = post(sam, m, race_id=rid, role="Bow")
    post(sam, m, race_id=rid, role="Trim")
    respond(sam, signup(client(), posting_id=bow["id"]).json()["id"])
    assert delete(sam, bow['id']).status_code == 200
    assert board_spots() == {"Trim": 1}
    call(sam, "put", f"/api/crew/skipper/boats/{m.id}/info", {"crew_size": 4})      # 3 places: bow, trimmer, one more
    assert board_spots() == {"Trim": 1, "Crew": 1}
    edit(sam, CrewPosting.objects.get(auto=True), is_open=False)
    assert board_spots() == {"Trim": 1}


def test_a_sailor_who_leaves_hears_about_other_boats_not_the_one_they_left(world, mail):
    enter(world, size=3)
    su = CrewSignup.objects.create(boat=world["mine"], user=make_user("casey", "crew"), name="Casey", email="casey@example.org", status="accepted")
    assert call(sign_in("casey"), "post", f"/api/crew/my/signups/{su.id}/leave").status_code == 200
    mail.clear()
    call_command("crew_cron")
    assert board_spots() == {"Crew": 2} and mail == []
    post(sign_in("olly"), world["other"], race_id=world["race"].id)
    call_command("crew_cron")
    assert len(to(mail, "casey@example.org")) == 1 and "Brisa" in to(mail, "casey@example.org")[0][1]


def test_an_opening_with_its_own_number_comes_back_when_the_boat_does(world, mail):
    enter(world, size=4)
    season.run_reminders()
    sam, url = sign_in("sam"), f"/api/crew/skipper/boats/{world['mine'].id}/races"
    edit(sam, CrewPosting.objects.get(), spots=1)
    for racing, shown in ((False, {}), (True, {"Crew": 1})):
        assert call(sam, "post", url, {"race_ids": [world["race"].id], "racing": racing}).status_code == 200
        assert board_spots() == shown


@pytest.mark.parametrize("size", [None, 3])
def test_a_no_from_someone_with_two_requests_frees_their_place(world, mail, size):
    enter(world, size=size)
    sam, m, rid = sign_in("sam"), world["mine"], world["race"].id
    BoatCrewInfo.objects.update_or_create(boat=m, defaults={"contact_email": "sam@example.org"})
    p = post(sam, m, race_id=rid, role="Bow")
    single = signup(client(), posting_id=p["id"]).json()["id"]
    regular = signup(client(), boat_id=m.id).json()["id"]
    for pk in (single, regular):
        assert respond(sam, pk).status_code == 200
    before = board_spots()
    mail.clear()
    season.answer(CrewSignup.objects.get(pk=regular), season.Target("race", world["race"]), "out", "crew")
    assert len(to(mail, "sam@example.org")) == 1 and "cannot sail" in to(mail, "sam@example.org")[0][2]
    assert call(sam, "get", f"/api/crew/skipper/boats/{m.id}/roster").json()["races"][0]["in_count"] == 0
    assert board_spots() == {**before, "Bow": 1} and CrewSignup.objects.get(pk=single).status == "withdrawn"


def test_no_follow_up_is_promised_for_an_opening_that_is_already_there(world, mail):
    p = post(sign_in("sam"), world["mine"], race_id=world["race"].id, spots=2)       # sam has no email address on file
    r = signup(client(), posting_id=p["id"]).json()
    assert (r["skipper_told"], r["will_email"]) == (False, False)
    call_command("crew_cron")
    assert to(mail, "casey@example.org") == []
    signup(client(), boat_id=world["other"].id, race_id=world["race"].id, email="early@example.org")
    post(sign_in("olly"), world["other"], race_id=world["race"].id)
    call_command("crew_cron")
    assert len(to(mail, "early@example.org")) == 1 and "To ask for this opening" not in to(mail, "early@example.org")[0][2]


def test_the_skipper_is_not_told_a_spot_opened_when_their_number_stands(world, mail):
    enter(world, size=3)
    ann = CrewSignup.objects.create(boat=world["mine"], name="Ann", email="ann@example.org", status="accepted")
    season.run_reminders()
    edit(sign_in("sam"), CrewPosting.objects.get(), spots=2)
    mail.clear()
    season.answer(ann, season.Target("race", world["race"]), "out", "crew")
    assert board_spots() == {"Crew": 2} and "spot has been opened" not in to(mail, "sam@example.org")[0][2]
