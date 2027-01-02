"""Crew board when things change under people: a boat pulls out, a page is out of date, a sailor leaves, a season recruit
meets a full race, an email does not go."""
from datetime import date, timedelta

import pytest

from boats.models import Boat
from crew import alerts, season
from crew.models import BoatCrewInfo, BoatManager, BoatRaceChoice, CrewPosting, CrewRaceStatus, CrewSignup
from racing.models import Race

from .test_crew import call, client, make_user, sign_in, signup, world  # noqa: F401
from .test_crew_launch import board_spots, edit, enter, outside, post, respond, to
from .test_crew_series import mail  # noqa: F401

pytestmark = pytest.mark.django_db


def sail(c, boat, target, on):
    """The skipper ticks or un-ticks a club race or an outside event."""
    if isinstance(target, Race):
        r = call(c, "post", f"/api/crew/skipper/boats/{boat.id}/races", {"race_ids": [target.id], "racing": on})
    else:
        r = call(c, "post", f"/api/crew/skipper/boats/{boat.id}/events/{target.id}", {"entered": on})
    assert r.status_code == 200, r.content
    return r.json()


def key(target):
    return {"race_id" if isinstance(target, Race) else "event_id": target.id}


def shown(c, pk):
    """The opening as the skipper's page has it."""
    return next(p for b in call(c, "get", "/api/crew/skipper/overview").json()["boats"] for p in b["postings"] if p["id"] == pk)


def save(c, p, **changes):
    """Send the page's copy of an opening back, as the edit form does."""
    return call(c, "put", f"/api/crew/skipper/postings/{p['id']}", {**p, **changes})


def accepted(boat, name="Ann", **kw):
    return CrewSignup.objects.create(boat=boat, name=name, email=f"{name.lower()}@example.org", status="accepted", **kw)


def second_race(world, **kw):
    return Race.objects.create(**{"series": world["race"].series, "number": 2, "date": date.today() + timedelta(days=10), **kw})


@pytest.fixture(params=["entered race", "added race", "event"])
def target(request, world):  # noqa: F811
    """Something the boat is sailing: entered by the committee, added by the skipper, or hosted by another club."""
    if request.param == "entered race":
        enter(world)
        return world["race"]
    t = world["race"] if request.param == "added race" else outside()
    sail(sign_in("sam"), world["mine"], t, True)
    return t


# ---- the boat pulls out ------------------------------------------------------------------------------------------
def test_a_boat_that_pulled_out_takes_nobody_new(world, mail, target):
    sam, m = sign_in("sam"), world["mine"]
    waiting = signup(client(), boat_id=m.id, **key(target)).json()["id"]
    sail(sam, m, target, False)
    mail.clear()
    r = respond(sam, waiting)
    assert r.status_code == 409 and "not sailing" in r.json()["detail"]
    assert respond(sam, waiting, over=True).status_code == 409
    assert CrewSignup.objects.get(pk=waiting).status == "pending"
    r = signup(client(), boat_id=m.id, email="late@example.org", **key(target))
    assert r.status_code == 409 and "not sailing" in r.json()["detail"]
    assert mail == [] and not CrewSignup.objects.filter(email="late@example.org").exists()
    # other boats and the event itself carry on
    assert signup(client(), boat_id=world["other"].id, email="late@example.org", **key(target)).status_code == 200
    sail(sam, m, target, True)
    assert respond(sam, waiting).status_code == 200


def test_a_request_can_still_be_declined_after_the_boat_pulled_out(world, mail, target):
    sam, m = sign_in("sam"), world["mine"]
    waiting = signup(client(), boat_id=m.id, **key(target)).json()["id"]
    sail(sam, m, target, False)
    assert respond(sam, waiting, "declined").status_code == 200


def test_both_screens_say_the_boat_pulled_out_and_places_are_kept(world, mail, target):
    sam, m = sign_in("sam"), world["mine"]
    u = make_user("ann", "crew")
    ids = [accepted(m, **key(target)).id, signup(client(), boat_id=m.id, **key(target)).json()["id"]]
    CrewSignup.objects.update(user=u)
    ann = sign_in("ann")

    def screens():
        return ({x["id"]: x["called_off"] for x in call(ann, "get", "/api/crew/my/signups").json()},
                {x["id"]: x["called_off"] for x in call(sam, "get", "/api/crew/skipper/signups").json()},
                {x["signup_id"]: x["called_off"] for x in call(sam, "get", f"/api/crew/skipper/boats/{m.id}/roster").json()["crew"]})
    for on, word in ((False, "boat"), (True, "")):
        sail(sam, m, target, on)
        assert screens() == ({i: word for i in ids}, {i: word for i in ids}, {ids[0]: word})
        assert [CrewSignup.objects.get(pk=i).status for i in ids] == ["accepted", "pending"]


def test_the_sailor_sees_when_the_whole_event_is_off(world):
    u, ev = make_user("ann", "crew"), outside()
    for kw in ({"race": world["race"]}, {"event": ev}):
        accepted(world["mine"], user=u, **kw)
    Race.objects.update(status="cancelled")
    ev.active = False
    ev.save()
    assert [x["called_off"] for x in call(sign_in("ann"), "get", "/api/crew/my/signups").json()] == ["event", "event"]


def test_crew_are_told_once_when_the_boat_pulls_out_and_once_when_it_returns(world, mail, target):
    sam, m = sign_in("sam"), world["mine"]
    accepted(m, **key(target))
    accepted(m, "Reg")
    accepted(world["other"], "Zoe", **key(target))
    signup(client(), boat_id=m.id, **key(target))
    for on, words in ((False, "is not racing"), (True, "racing after all")):
        mail.clear()
        for _ in range(2):
            sail(sam, m, target, on)
        assert sorted((a, words in subject) for a, subject, _ in mail) == [("ann@example.org", True), ("reg@example.org", True)]


def test_a_sailor_who_withdrew_meanwhile_hears_nothing_more(world, mail, target):
    sam, m = sign_in("sam"), world["mine"]
    r = signup(client(), boat_id=m.id, **key(target)).json()
    respond(sam, r["id"])
    sail(sam, m, target, False)
    call(client(), "post", "/api/crew/signups/withdraw", {"token": r["token"]})
    mail.clear()
    sail(sam, m, target, True)
    assert mail == [] and respond(sam, r["id"]).status_code == 409


def test_regular_crew_cannot_answer_for_a_race_their_boat_left(world, mail, target):
    sam, m = sign_in("sam"), world["mine"]
    reg = accepted(m, user=make_user("ann", "crew"))
    t = season.Target("race" if isinstance(target, Race) else "event", target)
    sail(sam, m, target, False)
    mail.clear()
    link = {"signup_id": reg.id, "target": t.key, "token": season.rsvp_token(reg.id, t.key)}
    assert call(client(), "post", "/api/crew/rsvp", link).json()["status"] == "cancelled"
    assert call(client(), "post", "/api/crew/rsvp/answer", {**link, "status": "out"}).status_code == 409
    ann = sign_in("ann")
    assert {x["key"]: x["status"] for x in call(ann, "get", f"/api/crew/my/signups/{reg.id}/races").json()}[t.key] == "cancelled"
    assert call(ann, "post", f"/api/crew/my/signups/{reg.id}/races/{t.key}", {"status": "out"}).status_code == 409
    assert mail == [] and not CrewRaceStatus.objects.exists()


def test_a_series_the_boat_has_left_altogether_takes_nobody(world, mail):
    enter(world)
    sam, m, ser, last = sign_in("sam"), world["mine"], world["race"].series, second_race(world)
    sail(sam, m, world["race"], False)
    waiting = signup(client(), boat_id=m.id, series_id=ser.id).json()["id"]              # one race left: fine
    sail(sam, m, last, False)
    assert signup(client(), boat_id=m.id, series_id=ser.id, email="late@example.org").status_code == 409
    assert respond(sam, waiting).status_code == 409
    sail(sam, m, last, True)
    assert respond(sam, waiting).status_code == 200


def test_posting_for_a_race_the_boat_left_brings_it_back(world, mail, target):
    sam, m = sign_in("sam"), world["mine"]
    accepted(m, **key(target))
    sail(sam, m, target, False)
    mail.clear()
    p = post(sam, m, role="Bow", spots=2, **key(target))
    assert len(to(mail, "ann@example.org")) == 1 and "after all" in mail[0][1]
    assert signup(client(), posting_id=p["id"]).status_code == 200
    assert len(call(sam, "get", f"/api/crew/skipper/boats/{m.id}/roster").json()["races"]) == 1


def test_an_opening_left_open_for_a_race_the_boat_left_is_not_offered(world, mail):
    """As some were saved before: open, for a race the skipper had cancelled."""
    p = CrewPosting.objects.create(boat=world["mine"], race=world["race"], role="Bow")
    BoatRaceChoice.objects.create(boat=world["mine"], race=world["race"], racing=False)
    pk = signup(client(), race_id=world["race"].id).json()["id"]
    sam = sign_in("sam")
    assert board_spots() == {} and alerts._open_postings(date.today()) == []
    assert signup(client(), posting_id=p.id).status_code == 409 and respond(sam, pk).status_code == 404
    assert shown(sam, p.id)["is_open"] is False                                            # and the skipper can see that
    assert save(sam, shown(sam, p.id), is_open=True).status_code == 200
    assert board_spots() == {"Bow": 1}


# ---- a page that is out of date: the skipper's ---------------------------------------------------------------------
def test_an_old_form_does_not_bring_the_boat_back(world, mail, target):
    sam, other_tab, m = sign_in("sam"), sign_in("sam"), world["mine"]
    p = post(sam, m, role="Bow", spots=1, **key(target))
    old = shown(sam, p["id"])
    sail(other_tab, m, target, False)
    mail.clear()
    r = save(sam, old, notes="Bring gloves")
    assert r.status_code == 409 and r.json()["code"] == "posting_changed"
    before_revisions = {k: v for k, v in old.items() if k != "rev"}                        # a page loaded before this release
    assert save(sam, before_revisions, notes="Bring gloves").status_code == 409
    row = CrewPosting.objects.get(pk=p["id"])
    assert (row.is_open, row.notes) == (False, "") and board_spots() == {} and mail == []
    assert signup(client(), boat_id=m.id, **key(target)).status_code == 409                # still cancelled
    assert save(sam, shown(sam, p["id"]), notes="Bring gloves").status_code == 200          # wording alone changes nothing
    assert board_spots() == {} and signup(client(), boat_id=m.id, **key(target)).status_code == 409
    assert save(sam, shown(sam, p["id"]), is_open=True).status_code == 200                  # this is meant
    assert board_spots() == {"Bow": 1} and signup(client(), posting_id=p["id"]).status_code == 200


def test_an_old_form_does_not_undo_any_other_change(world, mail):
    sam, m, later = sign_in("sam"), world["mine"], second_race(world)
    p = post(sam, m, race_id=world["race"].id, role="Bow", spots=1)
    for change in ({"is_open": False}, {"is_open": True}, {"race_id": later.id}, {"role": "Trim"}, {"spots": 3}, {"notes": "x"}):
        old = shown(sam, p["id"])
        assert save(sam, old, **change).status_code == 200
        assert save(sam, old, experience="Some").status_code == 409
        now = shown(sam, p["id"])
        assert now["experience"] == "" and {k: now[k] for k in change} == change


def test_moving_an_opening_to_a_race_the_boat_left_needs_an_up_to_date_page(world, mail):
    enter(world)
    sam, m, later = sign_in("sam"), world["mine"], second_race(world)
    p = post(sam, m, race_id=world["race"].id, role="Bow", spots=1)
    sail(sam, m, later, False)
    row = CrewPosting.objects.get(pk=p["id"])
    assert edit(sam, row, race_id=later.id).status_code == 409
    assert save(sam, shown(sam, p["id"]), race_id=later.id).status_code == 200
    assert signup(client(), boat_id=m.id, race_id=later.id).status_code == 200


# ---- a page that is out of date: the sailor's ----------------------------------------------------------------------
@pytest.mark.parametrize("was", ["race", "event", "any race"])
def test_an_opening_that_moved_is_not_signed_up_for_by_mistake(world, mail, was):
    BoatCrewInfo.objects.create(boat=world["mine"], contact_email="sam@example.org")
    sam, m, later, ev = sign_in("sam"), world["mine"], second_race(world), outside()
    first = {"race": {"race_id": world["race"].id, "event_id": None}, "event": {"race_id": None, "event_id": ev.id},
             "any race": {"race_id": None, "event_id": None}}[was]
    p = post(sam, m, role="Bow", spots=1, **first)
    assert save(sam, shown(sam, p["id"]), race_id=later.id, event_id=None).status_code == 200
    mail.clear()
    r = signup(client(), posting_id=p["id"], boat_id=m.id, **first)
    assert r.status_code == 409 and r.json()["code"] == "opening_changed" and "Race 2" in r.json()["detail"]
    assert not CrewSignup.objects.exists() and mail == []
    r = signup(client(), posting_id=p["id"], boat_id=m.id, race_id=later.id, event_id=None).json()
    assert (r["boat"], r["role"]) == ("Alba", "Bow") and "Race 2" in r["race"]              # the receipt says what was saved


@pytest.mark.parametrize("change", ["role", "date"])
def test_an_opening_whose_position_or_date_changed_is_shown_again_first(world, mail, change):
    sam, rid = sign_in("sam"), world["race"].id
    p = post(sam, world["mine"], race_id=rid, role="Bow", spots=1)
    seen = client().get("/api/crew/board").json()["boats"][0]["postings"][0]
    if change == "role":
        save(sam, shown(sam, p["id"]), role="Trim")
    else:
        Race.objects.update(date=date.today() + timedelta(days=30))
    body = {"posting_id": p["id"], "race_id": rid, "posting_key": seen["key"]}
    assert signup(client(), **body).status_code == 409 and not CrewSignup.objects.exists()
    fresh = client().get("/api/crew/board").json()["boats"][0]["postings"][0]
    assert signup(client(), **{**body, "posting_key": fresh["key"]}).status_code == 200


# ---- leaving a boat --------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("by_series", [False, True])
def test_a_boat_cannot_take_back_someone_who_left_it(world, mail, by_series):
    enter(world, size=4)
    su = accepted(world["mine"], "Casey", user=make_user("casey", "crew"), series=world["race"].series if by_series else None)
    casey, sam = sign_in("casey"), sign_in("sam")
    season.run_reminders()
    assert call(casey, "post", f"/api/crew/my/signups/{su.id}/leave").status_code == 200
    mail.clear()
    assert call(sam, "get", "/api/crew/skipper/signups").json() == []
    for body in ({}, {"boat_id": world["mine"].id}, {"over": True}):
        assert respond(sam, su.id, **body).status_code == 404
    assert mail == []
    BoatManager.objects.create(user=BoatManager.objects.get(boat=world["mine"]).user, boat=world["other"])
    post(sam, world["other"], race_id=world["race"].id)                                    # now with a second boat
    row = next(x for x in call(sam, "get", "/api/crew/skipper/signups").json() if x["id"] == su.id)
    assert row["boat_ids"] == [world["other"].id]
    assert respond(sam, su.id, boat_id=world["mine"].id).status_code == 422
    fresh = signup(client(), boat_id=world["mine"].id, race_id=world["race"].id)            # their own idea: welcome back
    assert fresh.status_code == 200 and respond(sam, fresh.json()["id"]).status_code == 200
    assert respond(sam, su.id, boat_id=world["other"].id).status_code == 200 and CrewSignup.objects.get(pk=su.id).boat == world["other"]


def test_every_boat_a_sailor_left_is_remembered(world, mail):
    casey = make_user("casey", "crew")
    offer = CrewSignup.objects.create(name="Casey", email="Casey@example.org", user=casey, race=world["race"])
    su = accepted(world["mine"], "Casey", user=casey)
    c, sam, olly = sign_in("casey"), sign_in("sam"), sign_in("olly")
    for s, boat in ((sam, world["mine"]), (olly, world["other"])):
        post(s, boat, race_id=world["race"].id, spots=3)
    assert call(c, "post", f"/api/crew/my/signups/{su.id}/leave").status_code == 200
    assert respond(olly, su.id, boat_id=world["other"].id).status_code == 200
    rev = next(x["rev"] for x in call(c, "get", "/api/crew/my/signups").json() if x["id"] == su.id)
    assert call(c, "post", f"/api/crew/my/signups/{su.id}/leave?rev={rev}").status_code == 200
    for s in (sam, olly):                                                                   # nor by an older offer of theirs
        assert call(s, "get", "/api/crew/skipper/signups").json() == []
        assert [respond(s, pk).status_code for pk in (su.id, offer.id)] == [404, 404]


@pytest.mark.parametrize("size", [None, 3])
def test_withdrawing_from_one_race_takes_regular_crew_off_that_race(world, mail, size):
    enter(world, size=size)
    BoatCrewInfo.objects.update_or_create(boat=world["mine"], defaults={"contact_email": "sam@example.org"})
    sam, m, later = sign_in("sam"), world["mine"], second_race(world)
    p = post(sam, m, race_id=world["race"].id, role="Bow")
    one = signup(client(), posting_id=p["id"]).json()
    respond(sam, one["id"])
    respond(sam, signup(client(), boat_id=m.id).json()["id"])
    before = board_spots()
    mail.clear()
    assert call(client(), "post", "/api/crew/signups/withdraw", {"token": one["token"]}).json()["status"] == "withdrawn"
    races = {r["label"]: r["in_count"] for r in call(sam, "get", f"/api/crew/skipper/boats/{m.id}/roster").json()["races"]}
    assert list(races.values()) == [0, 1] and later                                         # still aboard for the others
    assert len(to(mail, "sam@example.org")) == 1 and board_spots() == {**before, "Bow": 1}


def test_a_no_covers_a_sailor_who_is_regular_crew_twice(world, mail):
    """For the season and again for the series: one person, one answer."""
    enter(world, size=3)
    both = [accepted(world["mine"]), accepted(world["mine"], series=world["race"].series)]
    sam, t = sign_in("sam"), season.Target("race", world["race"])
    for su in both:
        for status, n in (("out", 0), ("in", 1)):
            season.answer(su, t, status, "crew")
            race = call(sam, "get", f"/api/crew/skipper/boats/{world['mine'].id}/roster").json()["races"][0]
            assert race["in_count"] == n and board_spots() == {"Crew": 2 - n}


# ---- season crew and a race that is already full -----------------------------------------------------------------------
def test_season_crew_get_the_full_race_warning_in_either_order(world, mail):
    enter(world, size=2)
    second_race(world)
    sam, m, rid = sign_in("sam"), world["mine"], world["race"].id
    season.run_reminders()
    one, reg = (signup(client(), boat_id=m.id, email=f"{n}@example.org", **kw).json()["id"] for n, kw in (("one", {"race_id": rid}), ("reg", {})))
    for first, then in ((one, reg), (reg, one)):
        CrewSignup.objects.update(status="pending", accepted_at=None)
        season.run_reminders()
        mail.clear()
        assert respond(sam, first).status_code == 200
        r = respond(sam, then)
        assert r.status_code == 409 and r.json()["code"] == "opening_full" and "Race 1" in r.json()["detail"]
        assert "Race 2" not in r.json()["detail"] and len(mail) == 1
        assert respond(sam, then, over=True).status_code == 200


def test_the_warning_for_season_crew_counts_people_and_their_answers(world, mail):
    enter(world, size=2)
    sam, m, ser, later = sign_in("sam"), world["mine"], world["race"].series, second_race(world)
    ann = accepted(m, series=ser)
    bob = CrewSignup.objects.create(boat=m, name="Bob", email="bob@example.org")
    assert "Race 1" in respond(sam, bob.id).json()["detail"]                                # a series and a season overlap
    again = CrewSignup.objects.create(boat=m, name="Ann", email="ANN@example.org ")
    assert respond(sam, again.id).status_code == 200                                         # Ann is aboard already
    CrewSignup.objects.filter(pk=again.id).delete()
    season.answer(ann, season.Target("race", world["race"]), "out", "crew")
    detail = respond(sam, bob.id).json()["detail"]
    assert "Race 1" not in detail and "Race 2" in detail
    season.answer(ann, season.Target("race", later), "out", "crew")
    assert respond(sam, bob.id).status_code == 200                                           # she sails neither


def test_the_warning_for_season_crew_looks_only_at_what_they_would_sail(world, mail):
    enter(world, size=2)
    sam, m, ev = sign_in("sam"), world["mine"], outside()
    sail(sam, m, ev, True)
    accepted(m, event=ev)
    ser = CrewSignup.objects.create(boat=m, name="Sid", email="sid@example.org", series=world["race"].series)
    everything = CrewSignup.objects.create(boat=m, name="Bob", email="bob@example.org")
    assert "Island Race" in respond(sam, everything.id).json()["detail"]                    # events count for the season
    assert respond(sam, ser.id).status_code == 200                                           # and not for one series
    sail(sam, m, ev, False)
    CrewSignup.objects.filter(pk=ser.id).update(status="withdrawn")
    assert respond(sam, everything.id).status_code == 200                                    # nor once the boat is out of it


def test_the_warning_for_season_crew_uses_hand_posted_openings_and_race_sizes(world, mail):
    enter(world)
    sam, m, rid = sign_in("sam"), world["mine"], world["race"].id
    post(sam, m, race_id=rid, role="Bow", spots=1)
    accepted(m, race=world["race"])
    bob = CrewSignup.objects.create(boat=m, name="Bob", email="bob@example.org")
    assert respond(sam, bob.id).status_code == 409                                           # no crew size: one spot, taken
    call(sam, "put", f"/api/crew/skipper/boats/{m.id}/info", {"crew_size": 2})
    assert respond(sam, bob.id).status_code == 409
    call(sam, "post", f"/api/crew/skipper/boats/{m.id}/targets/race-{rid}/size", {"size": 3})
    assert respond(sam, bob.id).status_code == 200


# ---- who was really emailed ----------------------------------------------------------------------------------------------
def test_an_email_that_failed_does_not_count_as_telling_the_skipper(world, mail, monkeypatch, settings):
    settings.CREW_COMMITTEE_EMAIL = "committee@example.org"
    ghost = Boat.objects.create(name="Ghost", sail_number="9", contact_email="skip@example.org", is_member=True)
    works, tried, ok = alerts.send_mail, [], {"skip@example.org": False, "committee@example.org": True}
    monkeypatch.setattr(alerts, "send_mail", lambda a, s, b: tried.append(a) or (ok[a] and works(a, s, b)))

    def ask(n):
        r = signup(client(), boat_id=ghost.id, email=f"s{n}@example.org").json()
        return r["skipper_told"], r["told_earlier"], r["committee_told"], r["will_email"]
    assert ask(1) == ask(2) == (False, False, True, True)                                   # nobody reached: say so, and try the committee
    assert tried.count("skip@example.org") == 2                                              # and try the skipper again
    ok["committee@example.org"] = False
    assert ask(3) == (False, False, False, True)
    ok["skip@example.org"] = True
    assert ask(4) == (True, False, False, False)
    assert ask(5) == (True, True, False, False) and tried.count("skip@example.org") == 4     # once a week is enough
    CrewSignup.objects.filter(skipper_emailed_at__isnull=False).update(skipper_emailed_at=date.today() - timedelta(days=8))
    assert ask(6) == (True, False, False, False)


# ---- upgrading -----------------------------------------------------------------------------------------------------------
@pytest.mark.django_db(transaction=True)
def test_the_boat_someone_left_survives_the_upgrade():
    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor
    run = MigrationExecutor(connection)
    latest = run.loader.graph.leaf_nodes("crew")
    try:
        run.migrate([("crew", "0013_launch_fixes")])
        old = run.loader.project_state([("crew", "0013_launch_fixes")]).apps
        boat = old.get_model("boats", "Boat").objects.create(name="Alba", sail_number="12")
        rows = [old.get_model("crew", "CrewSignup").objects.create(name=n, email=f"{n}@example.org", left_boat=b) for n, b in (("a", boat), ("b", None))]
    finally:
        MigrationExecutor(connection).migrate(latest)
    assert [CrewSignup.objects.get(pk=r.pk).left_boats for r in rows] == [[boat.pk], []]
