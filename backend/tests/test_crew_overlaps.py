"""Crew board when commitments overlap: one person on a boat's crew in more than one way, a boat that is sailing something
for more than one reason, and a series with nothing left to sail."""
from datetime import date, timedelta

import pytest

from crew import season
from crew.models import BoatCrewInfo, BoatEvent, BoatRaceChoice, CrewPosting, CrewRaceStatus, CrewSignup
from racing.models import Race, Series

from .test_crew import call, client, make_user, sign_in, signup, world  # noqa: F401
from .test_crew_changes import accepted, key, sail, second_race, shown
from .test_crew_launch import board_spots, enter, outside, post, respond, to
from .test_crew_series import mail  # noqa: F401

pytestmark = pytest.mark.django_db
TODAY = date.today()


def asks(mail):  # noqa: F811
    return [m for m in mail if "Can you sail" in m[1]]


def after(days):
    return season.run_reminders(TODAY + timedelta(days=days))


def join(sam, world, **kw):  # noqa: F811
    """Ask for a place on the boat, and have the skipper accept."""
    r = signup(client(), boat_id=world["mine"].id, **kw).json()
    assert respond(sam, r["id"]).status_code == 200
    return CrewSignup.objects.get(pk=r["id"])


def rsvp(su, t, status=None):
    body = {"signup_id": su.id, "target": t.key, "token": season.rsvp_token(su.id, t.key)}
    return call(client(), "post", "/api/crew/rsvp/answer", {**body, "status": status}) if status else call(client(), "post", "/api/crew/rsvp", body)


def roster(sam, world):  # noqa: F811
    return call(sam, "get", f"/api/crew/skipper/boats/{world['mine'].id}/roster").json()


@pytest.fixture
def week(world):  # noqa: F811
    """A boat with room for one crew member, and a race seven days away: the day crew are asked."""
    Race.objects.update(date=TODAY + timedelta(days=7))
    world["race"].refresh_from_db()
    enter(world, size=2)
    world["t"] = season.Target("race", world["race"])
    world["ways"] = {"season": {}, "series": {"series_id": world["race"].series_id}}
    return world


# ---- one person, one question, one answer ------------------------------------------------------------------------------
@pytest.mark.parametrize("first,then", [("season", "series"), ("series", "season")])
@pytest.mark.parametrize("status", ["in", "out"])
@pytest.mark.parametrize("joins", ["before the question", "before the answer", "after the answer"])
def test_an_answer_holds_however_many_ways_a_sailor_is_on_the_crew(week, mail, first, then, status, joins):
    sam, t = sign_in("sam"), week["t"]
    su = join(sam, week, **week["ways"][first])
    if joins == "before the question":
        join(sam, week, **week["ways"][then])
    after(0)
    if joins == "before the answer":
        join(sam, week, **week["ways"][then])
    asked = CrewSignup.objects.get(pk=int(asks(mail)[0][2].split("?s=")[1].split("&")[0]))
    assert rsvp(asked, t, status).status_code == 200
    if joins == "after the answer":
        join(sam, week, **week["ways"][then])
    told = len(to(mail, "sam@example.org"))
    for days in (0, 0, 3, 3, 4, 4, 5):
        after(days)
    assert len(asks(mail)) == 1 and len(to(mail, "sam@example.org")) == told
    race = roster(sam, week)["races"][0]
    assert [(c["status"], c["answered_by"]) for c in race["crew"]] == [(status, "crew")]
    assert board_spots() == ({} if status == "in" else {"Crew": 1})
    assert {rsvp(s, t).json()["status"] for s in CrewSignup.objects.all()} == {status} and su.pk


@pytest.mark.parametrize("second", ["before the question", "before the reminder", "before the deadline"])
def test_a_sailor_on_the_crew_twice_gets_one_question_one_reminder_and_one_deadline(week, mail, second):
    sam = sign_in("sam")
    join(sam, week)
    counts = []
    for stage, days in (("before the question", 0), ("before the reminder", 3), ("before the deadline", 4)):
        if stage == second:
            join(sam, week, **week["ways"]["series"])
        counts.append([after(days), after(days)])
    none = {"asked": 0, "nudged": 0, "released": 0}
    assert counts == [[{**none, k: 1}, none] for k in ("asked", "nudged", "released")]
    assert len(asks(mail)) == 2 and len([m for m in mail if "no answer to the reminder" in m[2]]) == 1
    assert board_spots() == {"Crew": 1}


def test_the_deadline_checks_again_before_it_gives_a_place_away(week, mail):
    """The sailor answers, or the boat pulls out, while the job is already running."""
    sam, t = sign_in("sam"), week["t"]
    su = join(sam, week)
    after(0)
    rsvp(su, t, "in")
    mail.clear()
    season.answer(su, t, "out", "timeout")
    assert season.status_of(su, t) == "in" and mail == [] and board_spots() == {}
    CrewRaceStatus.objects.update(status="waiting", source="asked")
    sail(sam, week["mine"], week["race"], False)
    mail.clear()
    season.answer(su, t, "out", "timeout")
    assert season.status_of(su, t) == "waiting" and mail == []
    sail(sam, week["mine"], week["race"], True)
    CrewSignup.objects.update(status="withdrawn")
    mail.clear()
    season.answer(su, t, "out", "timeout")
    assert mail == [] and CrewRaceStatus.objects.get().status == "waiting"


def test_an_answer_from_someone_who_has_just_left_changes_nothing(week, mail):
    sam, su = sign_in("sam"), accepted(week["mine"])
    CrewSignup.objects.update(status="withdrawn")                                          # su still says accepted, as a page in flight would
    board = board_spots()
    season.answer(su, week["t"], "out", "crew")
    assert mail == [] and not CrewRaceStatus.objects.exists() and board_spots() == board and sam


@pytest.mark.parametrize("status", ["in", "out"])
def test_an_answer_outlives_the_request_it_was_given_on(week, mail, status):
    sam, t = sign_in("sam"), week["t"]
    su = join(sam, week)
    after(0)
    rsvp(su, t, status)
    other = join(sam, week, **week["ways"]["series"])
    CrewSignup.objects.filter(pk=su.pk).update(status="withdrawn")
    for days in (0, 3, 4):
        after(days)
    assert len(asks(mail)) == 1 and season.status_of(other, t) == status


def test_the_link_in_the_email_works_while_the_sailor_is_still_on_the_crew(week, mail):
    sam, t = sign_in("sam"), week["t"]
    su = join(sam, week)
    other = join(sam, week, **week["ways"]["series"])
    after(0)
    CrewSignup.objects.filter(pk=su.pk).update(status="withdrawn")
    assert rsvp(su, t, "in").status_code == 200 and season.status_of(other, t) == "in"
    CrewSignup.objects.filter(pk=other.pk).update(status="withdrawn")
    assert rsvp(su, t, "in").status_code == 404


def test_a_yes_beats_a_deadline_recorded_against_it_before(week, mail):
    """Rows as the reminder job could leave them: a yes on one place, and a missed deadline on the other."""
    sam, t = sign_in("sam"), week["t"]
    su, other = accepted(week["mine"]), accepted(week["mine"], series=week["race"].series)
    CrewRaceStatus.objects.create(signup=su, race=week["race"], status="in", source="crew")
    CrewRaceStatus.objects.create(signup=other, race=week["race"], status="out", source="timeout")
    after(4)
    assert roster(sam, week)["races"][0]["in_count"] == 1 and board_spots() == {}
    assert season.status_of(other, t) == "in"


def test_leaving_a_boat_ends_every_regular_place_on_it(week, mail):
    sam, m, ann = sign_in("sam"), week["mine"], make_user("ann", "crew")
    su, other = accepted(m, user=ann), accepted(m, user=ann, series=week["race"].series)
    ev = outside()
    once = accepted(m, user=ann, event=ev)
    assert call(sign_in("ann"), "post", f"/api/crew/my/signups/{su.id}/leave").status_code == 200
    other.refresh_from_db(), once.refresh_from_db()
    assert other.status == "withdrawn" and once.status == "accepted"                        # the event is a promise of its own
    assert "Island Race" in to(mail, "sam@example.org")[-1][2]                              # so the skipper is reminded of it
    assert [c["signup_id"] for c in roster(sam, week)["crew"]] == [once.id] and board_spots()["Crew"] == 1


def test_an_old_page_does_not_take_a_sailor_off_another_boat(week, mail):
    """One tab shows them on Alba's crew. They have since left it and joined Brisa."""
    su = accepted(week["mine"], user=make_user("ann", "crew"))
    ann, olly = sign_in("ann"), sign_in("olly")
    old = call(ann, "get", "/api/crew/my/signups").json()[0]["rev"]
    post(olly, week["other"], race_id=week["race"].id)
    call(ann, "post", f"/api/crew/my/signups/{su.id}/leave?rev={old}")
    assert respond(olly, su.id, boat_id=week["other"].id).status_code == 200
    mail.clear()
    for what in ("leave", "withdraw"):
        r = call(ann, "post", f"/api/crew/my/signups/{su.id}/{what}?rev={old}")
        assert r.status_code == 409 and r.json()["code"] == "signup_changed"
    su.refresh_from_db()
    assert (su.boat, su.status) == (week["other"], "accepted") and mail == []
    now = call(ann, "get", "/api/crew/my/signups").json()[0]["rev"]
    assert call(ann, "post", f"/api/crew/my/signups/{su.id}/withdraw?rev={now}").status_code == 200


@pytest.mark.parametrize("on", [False, True])
def test_one_email_per_sailor_however_many_ways_they_are_on_the_crew(week, mail, on):
    sam, m, later = sign_in("sam"), week["mine"], second_race(week)
    ser, both = week["race"].series, [week["race"].id, later.id]
    for kw in ({}, {"series": ser}, {"race": week["race"]}):
        accepted(m, **kw)
    CrewSignup.objects.filter(series=ser).update(email="ANN@example.org ")
    accepted(m, "Bob")
    accepted(m, "Zoe", race=later)
    accepted(week["other"], "Kim")
    bob = CrewSignup.objects.get(name="Bob")
    season.answer(bob, week["t"], "out", "crew")
    if on:
        call(sam, "post", f"/api/crew/skipper/boats/{m.id}/races", {"race_ids": both, "racing": False})
    mail.clear()
    r = call(sam, "post", f"/api/crew/skipper/boats/{m.id}/races", {"race_ids": both, "racing": on}).json()
    got = {a.strip().lower(): ["Race 1" in body, "Race 2" in body] for a, _, body in mail}
    assert got == {"ann@example.org": [True, True], "bob@example.org": [False, True], "zoe@example.org": [False, True]}
    assert len(mail) == r["notified"] == 3


def test_someone_out_as_regular_crew_but_accepted_for_the_race_is_told(week, mail):
    sam, m = sign_in("sam"), week["mine"]
    su = accepted(m)
    season.answer(su, week["t"], "out", "crew")
    accepted(m, race=week["race"])
    mail.clear()
    assert sail(sam, m, week["race"], False)["notified"] == 1


# ---- deleting an opening from a page that is out of date ------------------------------------------------------------------
def delete_as_shown(c, pk, rev="", who="crew/skipper"):
    return call(c, "delete", f"/api/{who}/postings/{pk}" + (f"?rev={rev}" if rev else ""))


@pytest.mark.parametrize("who,path", [("sam", "crew/skipper"), ("rc", "manage/crew")])
@pytest.mark.parametrize("change", ["race", "wording", "date", "boat pulled out"])
def test_an_old_page_cannot_delete_an_opening(world, mail, who, path, change):
    enter(world)
    sam, c, m, later = sign_in("sam"), sign_in(who), world["mine"], second_race(world)
    BoatCrewInfo.objects.create(boat=m, contact_email="sam@example.org")
    p = post(sam, m, race_id=world["race"].id, role="Bow", spots=2)
    old = p["rev"]
    if change == "race":
        assert call(sam, "put", f"/api/crew/skipper/postings/{p['id']}", {**p, "race_id": later.id}).status_code == 200
    elif change == "wording":
        assert call(sam, "put", f"/api/crew/skipper/postings/{p['id']}", {**p, "role": "Trim"}).status_code == 200
    elif change == "date":
        Race.objects.filter(pk=world["race"].pk).update(date=TODAY + timedelta(days=40))
    waiting = None
    if change != "boat pulled out":
        waiting = signup(client(), posting_id=p["id"]).json()["id"]
    else:
        sail(sam, m, world["race"], False)
    board = board_spots()
    mail.clear()
    for rev in (old, ""):                                                                  # "" is a page from before this check
        r = delete_as_shown(c, p["id"], rev, path)
        assert r.status_code == 409 and r.json()["code"] == "posting_changed"
    row = CrewPosting.objects.get(pk=p["id"])
    assert not row.removed and board_spots() == board and mail == []
    if waiting:
        assert CrewSignup.objects.get(pk=waiting).status == "pending"
    assert delete_as_shown(c, p["id"], shown(sam, p["id"])["rev"], path).status_code == 200
    assert CrewPosting.objects.get(pk=p["id"]).removed and board_spots() == {}
    if waiting:
        assert CrewSignup.objects.get(pk=waiting).status == "declined" and len(to(mail, "casey@example.org")) == 1
    assert delete_as_shown(c, p["id"], old, path).status_code == 404 and len(mail) == (1 if waiting else 0)


# ---- sailing it or not: one answer everywhere -----------------------------------------------------------------------------
def ticked(sam, boat, target):
    """Whether the skipper's race or event list shows the boat as sailing it."""
    if isinstance(target, Race):
        return next(r["racing"] for g in call(sam, "get", f"/api/crew/skipper/boats/{boat.id}/races").json() for r in g["races"] if r["id"] == target.id)
    return next(e["entered"] for e in call(sam, "get", f"/api/crew/skipper/boats/{boat.id}/events").json() if e["id"] == target.id)


def everywhere(sam, boat, target):
    """(ticked, on the roster, offered on the board, sailors may ask)"""
    t = season.Target("race" if isinstance(target, Race) else "event", target)
    r = signup(client(), boat_id=boat.id, email="probe@example.org", **key(target))
    CrewSignup.objects.filter(email="probe@example.org").delete()
    return (ticked(sam, boat, target), t.key in [x["key"] for x in call(sam, "get", f"/api/crew/skipper/boats/{boat.id}/roster").json()["races"]],
            bool(board_spots()), r.status_code == 200)


@pytest.fixture(params=["race", "event"])
def something(request, world):  # noqa: F811
    return world["race"] if request.param == "race" else outside()


@pytest.mark.parametrize("kind,why", [("race", "entered"), ("race", "ticked"), ("race", "recruiting"), ("event", "ticked"), ("event", "recruiting")])
def test_sailing_it_or_not_is_the_same_on_every_screen_through_every_change(world, mail, kind, why):
    sam, m, something = sign_in("sam"), world["mine"], world["race"] if kind == "race" else outside()
    if why == "entered":
        enter(world)
    elif why == "ticked":
        sail(sam, m, something, True)
    p = post(sam, m, role="Bow", spots=3, **key(something))                                  # "recruiting": this is all that says so
    assert everywhere(sam, m, something) == (True, True, True, True)
    respond(sam, signup(client(), posting_id=p["id"]).json()["id"])
    for _ in range(2):                                                                       # the second time round used to differ
        for on, words in ((False, "is not racing"), (True, "racing after all")):
            mail.clear()
            if on:
                post(sam, m, role="Trim", spots=3, **key(something))
                CrewPosting.objects.update(created_at=TODAY - timedelta(days=1))             # not a double tap next time
            else:
                assert sail(sam, m, something, False)["notified"] == 1
            assert [words in s for a, s, _ in mail] == [True]
            mail.clear()
            assert sail(sam, m, something, on)["notified"] == 0 and mail == []                # a retry, or a second tab
            assert everywhere(sam, m, something) == (on, on, on, on)
    sail(sam, m, something, False)
    after(0)
    assert everywhere(sam, m, something) == (False, False, False, False)


def test_a_boat_is_sailing_what_it_has_accepted_crew_for(world, mail, something):
    sam, m = sign_in("sam"), world["mine"]
    assert not ticked(sam, m, something)
    accepted(m, **key(something))
    assert ticked(sam, m, something)
    assert sail(sam, m, something, False)["notified"] == 1
    assert not ticked(sam, m, something) and roster(sam, world)["races"] == []
    assert sail(sam, m, something, True)["notified"] == 1 and ticked(sam, m, something)


def test_reopening_or_moving_an_opening_back_ticks_it_too(world, mail):
    sam, m, ev = sign_in("sam"), world["mine"], outside()
    accepted(m, event=ev)
    p = post(sam, m, role="Bow", spots=3, event_id=ev.id)
    sail(sam, m, ev, False)
    now = shown(sam, p["id"])
    assert call(sam, "put", f"/api/crew/skipper/postings/{p['id']}", {**now, "is_open": True}).status_code == 200
    assert ticked(sam, m, ev)
    call(sam, "put", f"/api/crew/skipper/postings/{p['id']}", {**shown(sam, p["id"]), "is_open": False})
    assert ticked(sam, m, ev)                                                                # closing an opening is not pulling out
    mail.clear()
    assert sail(sam, m, ev, False)["notified"] == 1


def test_a_no_is_kept_even_for_something_the_boat_was_not_down_for(world, mail, something):
    sam, m = sign_in("sam"), world["mine"]
    r = signup(client(), boat_id=m.id, **key(something)).json()
    assert sail(sam, m, something, False)["notified"] == 0
    assert respond(sam, r["id"]).status_code == 409 and mail[1:] == []
    assert BoatRaceChoice.objects.filter(racing=False).count() + BoatEvent.objects.filter(entered=False).count() == 1


# ---- a series with nothing left to sail -----------------------------------------------------------------------------------
@pytest.mark.parametrize("ending,word", [("past", "over"), ("sailed", "over"), ("cancelled", "event"), ("abandoned", "event"), ("completed", "over")])
def test_nobody_joins_a_series_that_has_nothing_left_to_sail(world, mail, ending, word):
    sam, m, ser = sign_in("sam"), world["mine"], world["race"].series
    u = make_user("casey", "crew")
    u.email = "casey@example.org"
    u.save()
    waiting = signup(client(), boat_id=m.id, series_id=ser.id).json()["id"]
    done = accepted(m, "Dee", series=ser, user=u)
    if ending == "past":
        Race.objects.update(date=TODAY - timedelta(days=1))
    elif ending == "completed":
        Race.objects.all().delete()
        Series.objects.update(status="complete")
    else:
        Race.objects.update(status=ending)
    mail.clear()
    for over in (False, True):
        assert respond(sam, waiting, over=over).status_code == 409
    assert signup(client(), boat_id=m.id, series_id=ser.id, email="late@example.org").status_code == 409
    assert mail == [] and not CrewSignup.objects.filter(email="late@example.org").exists()
    assert CrewSignup.objects.get(pk=waiting).status == "pending" and CrewSignup.objects.get(pk=done.id).status == "accepted"
    assert {x["id"]: x["called_off"] for x in call(sign_in("casey"), "get", "/api/crew/my/signups").json()} == {waiting: word, done.id: word}
    o = call(sam, "get", "/api/crew/skipper/overview").json()
    assert o["unseen"] == 0 and call(sam, "get", "/api/crew/skipper/signups").json() == []    # as for a single race that is over
    # the committee gives it a new date
    if ending == "completed":
        Series.objects.update(status="active")
        Race.objects.create(series=ser, number=1, date=TODAY + timedelta(days=20))
    Race.objects.update(date=TODAY + timedelta(days=20), status="scheduled")
    assert call(sam, "get", "/api/crew/skipper/overview").json()["unseen"] == 1
    assert respond(sam, waiting).status_code == 200 and len(to(mail, "casey@example.org")) == 1


def test_a_series_still_waiting_for_its_dates_takes_crew(world, mail):
    sam, m = sign_in("sam"), world["mine"]
    ser = Series.objects.create(name="Autumn", season=2027, status="active")
    r = signup(client(), boat_id=m.id, series_id=ser.id)
    assert r.status_code == 200 and respond(sam, r.json()["id"]).status_code == 200
    assert len(to(mail, "casey@example.org")) == 1


def test_a_series_with_one_race_left_takes_crew(world, mail):
    sam, m, later = sign_in("sam"), world["mine"], second_race(world)
    Race.objects.exclude(pk=later.pk).update(status="cancelled")
    r = signup(client(), boat_id=m.id, series_id=later.series_id)
    assert r.status_code == 200 and respond(sam, r.json()["id"]).status_code == 200
