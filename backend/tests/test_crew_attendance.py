"""Who is sailing: an answer belongs to the boat it was asked for, closing an opening is not pulling out, every screen gives
the same attendance, and a cancellation email that failed can be sent again."""
import re
from datetime import date, timedelta

import pytest

from crew import alerts, season
from crew.models import BoatManager, CrewPosting, CrewRaceStatus, CrewSignup, OutsideEvent
from racing.models import Race

from .test_crew import call, client, make_user, sign_in, signup, world  # noqa: F401
from .test_crew_changes import accepted, key, sail, second_race, shown
from .test_crew_launch import board_spots, enter, outside, post, respond, to
from .test_crew_overlaps import after, asks, delete_as_shown, join, roster, ticked, week  # noqa: F401
from .test_crew_series import mail  # noqa: F401

pytestmark = pytest.mark.django_db
TODAY = date.today()


def link_in(message) -> dict:
    """What the page sends back, read from the email itself."""
    s, r, t = re.search(r"rsvp\?s=(\d+)&r=([\w-]+)&t=(\w+)", message[2]).groups()
    return {"signup_id": int(s), "target": r, "token": t}


def opened(link):
    return call(client(), "post", "/api/crew/rsvp", link)


def reply(link, status):
    return call(client(), "post", "/api/crew/rsvp/answer", {**link, "status": status})


def my_signups(c):
    return {x["id"]: x for x in call(c, "get", "/api/crew/my/signups").json()}


def my_answer(c, su, t, status, rev=None):
    return call(c, "post", f"/api/crew/my/signups/{su.id}/races/{t.key}" + (f"?rev={rev}" if rev else ""), {"status": status})


def race_row(sam, world, t):  # noqa: F811
    return next((r for r in roster(sam, world)["races"] if r["key"] == t.key), None)


def signed_up_as_ann():
    u = make_user("ann", "crew")
    u.email = "ann@example.org"
    u.save()
    return u


# ---- an answer is for the boat that asked ------------------------------------------------------------------------------
@pytest.fixture
def moved(week, mail):  # noqa: F811
    """Ann was asked by Alba, left it, and is now on Brisa's crew for the same race. Her old email and page are still open."""
    week["race"].series.entries.create(boat=week["other"], fleet=week["race"].series.entries.first().fleet)
    su = accepted(week["mine"], user=signed_up_as_ann())
    ann, olly = sign_in("ann"), sign_in("olly")
    after(0)
    week.update(su=su, ann=ann, olly=olly, old_link=link_in(asks(mail)[0]), old_rev=my_signups(ann)[su.id]["rev"])
    post(olly, week["other"], race_id=week["race"].id)
    assert call(ann, "post", f"/api/crew/my/signups/{su.id}/leave").status_code == 200
    week["left"] = opened(week["old_link"])
    assert respond(olly, su.id, boat_id=week["other"].id).status_code == 200
    mail.clear()
    return week


@pytest.mark.parametrize("status", ["in", "out"])
def test_an_answer_for_a_boat_they_left_does_not_reach_the_new_one(moved, mail, status):
    su, t, board = moved["su"], moved["t"], board_spots()
    for r in (moved["left"], opened(moved["old_link"]), reply(moved["old_link"], status),
              my_answer(moved["ann"], su, t, status, moved["old_rev"]), my_answer(moved["ann"], su, t, status)):
        assert r.status_code == 409 and r.json()["code"] == "signup_changed"                 # not "the boat is not sailing"
        assert "Brisa" not in r.json()["detail"]
    assert mail == [] and not CrewRaceStatus.objects.exists() and board_spots() == board


def test_the_new_boats_own_question_can_be_answered(moved, mail):
    after(0)
    new = link_in(asks(mail)[0])
    assert new["token"] != moved["old_link"]["token"] and opened(new).json()["boat"] == "Brisa"
    assert reply(new, "out").status_code == 200
    assert season.status_of(CrewSignup.objects.get(pk=moved["su"].id), moved["t"]) == "out"
    now = my_signups(moved["ann"])[moved["su"].id]["rev"]
    assert my_answer(moved["ann"], moved["su"], moved["t"], "in", now).status_code == 200


def test_a_link_sent_before_this_release_still_works_for_someone_who_never_moved(week, mail):
    su = accepted(week["mine"])
    old = {"signup_id": su.id, "target": week["t"].key, "token": season.rsvp_token(su.id, week["t"].key)}
    assert reply(old, "out").status_code == 200
    CrewSignup.objects.update(boat=week["other"], left_boats=[week["mine"].id])
    assert reply(old, "in").status_code == 409
    assert opened({**old, "token": "wrong"}).status_code == 404


def test_an_answer_is_checked_again_when_it_is_saved(week, mail):
    su = accepted(week["mine"])                                                            # as read just before they moved
    CrewSignup.objects.update(boat=week["other"])
    assert season.answer(su, week["t"], "out", "crew") is False
    once = accepted(week["mine"], "Bob", race=week["race"])
    CrewSignup.objects.filter(pk=once.pk).update(status="withdrawn")
    assert season.answer(once, week["t"], "out", "skipper") is False
    assert mail == [] and not CrewRaceStatus.objects.exists()


def test_an_old_page_of_a_skipper_with_two_boats_does_not_touch_the_other(week, mail):
    sam, a, b, t = sign_in("sam"), week["mine"], week["other"], week["t"]
    BoatManager.objects.create(user=BoatManager.objects.get(boat=a).user, boat=b)
    su = accepted(a, user=signed_up_as_ann())
    post(sam, b, race_id=week["race"].id)
    row = next(x for x in call(sam, "get", "/api/crew/skipper/signups").json() if x["id"] == su.id)
    call(sign_in("ann"), "post", f"/api/crew/my/signups/{su.id}/leave")
    offer = next(x for x in call(sam, "get", "/api/crew/skipper/signups").json() if x["id"] == su.id)
    assert respond(sam, su.id, boat_id=b.id, rev=offer["rev"]).status_code == 200
    mail.clear()
    r = call(sam, "post", f"/api/crew/skipper/signups/{su.id}/targets/{t.key}", {"status": "out", "boat_id": a.id})
    assert r.status_code == 409 and r.json()["code"] == "signup_changed"
    for status in ("declined", "accepted"):
        assert respond(sam, su.id, status, rev=row["rev"]).status_code == 409
    su.refresh_from_db()
    assert (su.boat, su.status) == (b, "accepted") and mail == [] and not CrewRaceStatus.objects.exists()
    assert call(sam, "post", f"/api/crew/skipper/signups/{su.id}/targets/{t.key}", {"status": "out", "boat_id": b.id}).status_code == 200


# ---- closing an opening is not pulling out --------------------------------------------------------------------------------
@pytest.fixture(params=["race", "event"])
def only_recruiting(request, world, mail):  # noqa: F811
    """A regular has said yes to something only a hand-posted opening says the boat is sailing."""
    if request.param == "race":
        Race.objects.update(date=TODAY + timedelta(days=7))
        world["race"].refresh_from_db()
        target = world["race"]
    else:
        target = outside(days=7)
    world.update(sam=sign_in("sam"), target=target, t=season.Target(request.param, target), su=accepted(world["mine"]))
    world["p"] = post(world["sam"], world["mine"], role="Bow", **key(target))
    after(0)
    world["link"] = link_in(asks(mail)[0])
    assert reply(world["link"], "in").status_code == 200
    mail.clear()
    return world


def stop(w, how):
    p = shown(w["sam"], w["p"]["id"])
    if how == "delete":
        return delete_as_shown(w["sam"], p["id"], p["rev"])
    if how == "move":
        later = second_race(w)
        p = {**p, "race_id": later.id, "event_id": None}
    else:
        p = {**p, "is_open": False}
    return call(w["sam"], "put", f"/api/crew/skipper/postings/{p['id']}", p)


@pytest.mark.parametrize("how", ["close", "delete", "move"])
@pytest.mark.parametrize("answered", ["in", "waiting", "not asked"])
def test_ending_recruitment_leaves_the_crew_on_the_roster(only_recruiting, mail, how, answered):
    w = only_recruiting
    if answered == "waiting":
        CrewRaceStatus.objects.update(status="waiting", source="asked")
    elif answered == "not asked":
        CrewRaceStatus.objects.all().delete()
    assert stop(w, how).status_code == 200
    assert ticked(w["sam"], w["mine"], w["target"]) and race_row(w["sam"], w, w["t"]) and mail == []
    assert opened(w["link"]).json()["status"] == ("in" if answered == "not asked" else answered)
    assert sail(w["sam"], w["mine"], w["target"], False)["notified"] == 1                    # only this cancels it
    assert not ticked(w["sam"], w["mine"], w["target"]) and race_row(w["sam"], w, w["t"]) is None
    assert opened(w["link"]).json()["status"] == "cancelled" and reply(w["link"], "out").status_code == 409
    assert len(mail) == 1 and w["t"].label.split(" (")[0] not in str(board_spots())


def test_reopening_after_closing_tells_nobody_and_after_cancelling_tells_them_once(only_recruiting, mail):
    w = only_recruiting
    for cancel in (False, True):
        stop(w, "close")
        if cancel:
            sail(w["sam"], w["mine"], w["target"], False)
        mail.clear()
        p = shown(w["sam"], w["p"]["id"])
        assert call(w["sam"], "put", f"/api/crew/skipper/postings/{p['id']}", {**p, "is_open": True}).status_code == 200
        assert len(mail) == cancel and ticked(w["sam"], w["mine"], w["target"]) and board_spots() == {"Bow": 1}


def test_closing_keeps_the_race_even_before_there_is_crew(world, mail):
    sam, m, ev = sign_in("sam"), world["mine"], outside()
    w = {"sam": sam, "p": post(sam, m, role="Bow", event_id=ev.id)}
    stop(w, "close")
    assert ticked(sam, m, ev)


def test_an_opening_posted_by_mistake_can_be_deleted_without_a_trace(world, mail):
    sam, m, ev = sign_in("sam"), world["mine"], outside()
    stop({"sam": sam, "p": post(sam, m, role="Bow", event_id=ev.id)}, "delete")
    assert not ticked(sam, m, ev) and roster(sam, world)["races"] == []


@pytest.mark.parametrize("goes", ["withdraws", "is declined", "is deleted by the committee"])
def test_a_race_stays_when_the_one_sailor_accepted_for_it_goes(world, mail, goes):
    sam, m, ev = sign_in("sam"), world["mine"], outside()
    accepted(m, "Reg")
    r = signup(client(), boat_id=m.id, event_id=ev.id).json()
    respond(sam, r["id"])
    if goes == "withdraws":
        call(client(), "post", "/api/crew/signups/withdraw", {"token": r["token"]})
    elif goes == "is deleted by the committee":
        make_user("rita", "rc")
        assert call(sign_in("rita"), "delete", f"/api/manage/crew/signups/{r['id']}").status_code == 200
    else:
        respond(sam, r["id"], "declined")
    assert ticked(sam, m, ev) and roster(sam, world)["races"][0]["in_count"] == 1


def test_an_answer_cannot_bring_back_a_race_the_boat_is_not_sailing(world, mail):
    """Nothing says the boat is sailing it. A No used to post a public opening for it."""
    su, t = accepted(world["mine"], user=signed_up_as_ann()), season.Target("race", world["race"])
    link = {"signup_id": su.id, "target": t.key, "token": season.rsvp_token(su.id, t.key)}
    assert opened(link).json()["status"] == "cancelled"
    assert reply(link, "out").status_code == 409 and my_answer(sign_in("ann"), su, t, "out").status_code == 409
    assert board_spots() == {} and mail == [] and not CrewPosting.objects.exists()


# ---- one attendance, whatever the screen --------------------------------------------------------------------------------------
@pytest.fixture(params=[None, 2], ids=["openings by hand", "crew size"])
def both(request, week, mail):  # noqa: F811
    """Ann is regular crew, and is accepted for the race by itself as well."""
    if request.param is None:
        from crew.models import BoatCrewInfo
        BoatCrewInfo.objects.update(crew_size=None)
    week.update(sam=sign_in("sam"), user=signed_up_as_ann())
    week["ann"] = sign_in("ann")
    return week


def views(w, link, su):
    """The reminder page, Ann's own list, and the skipper's roster."""
    mine = next(x["status"] for x in call(w["ann"], "get", f"/api/crew/my/signups/{su.id}/races").json() if x["key"] == w["t"].key)
    row = race_row(w["sam"], w, w["t"])
    assert len(row["crew"]) == 1 and row["in_count"] == (row["crew"][0]["status"] == "in")
    return {opened(link).json()["status"], mine, row["crew"][0]["status"]}


@pytest.mark.parametrize("path", ["email", "page"])
def test_a_later_yes_from_the_skipper_for_one_race_shows_everywhere_and_can_be_given_up(both, mail, path):
    w, t = both, both["t"]
    su = accepted(w["mine"], user=w["user"])
    after(0)
    link = link_in(asks(mail)[0])
    assert reply(link, "out").status_code == 200
    vacancy = board_spots()
    assert vacancy == {"Crew": 1} and views(w, link, su) == {"out"}
    once = join(w["sam"], w, race_id=w["race"].id, name="Ann", email="Ann@example.org")
    assert views(w, link, su) == {"in"} and board_spots() == {}
    assert opened(link).json()["separate"] is True                                           # the page says why
    assert next(x for x in call(w["ann"], "get", f"/api/crew/my/signups/{su.id}/races").json() if x["key"] == t.key)["separate"] is True
    mail.clear()
    for _ in range(2):                                                                       # a No gives up both, once
        r = reply(link, "out") if path == "email" else my_answer(w["ann"], su, t, "out")
        assert r.status_code == 200 and views(w, link, su) == {"out"}
        assert len(to(mail, "sam@example.org")) == 1 and board_spots() == vacancy
    once.refresh_from_db()
    assert once.status == "withdrawn" and opened(link).json()["separate"] is False
    assert reply(link, "in").status_code == 200 and views(w, link, su) == {"in"} and board_spots() == {}


def test_a_regular_who_joined_after_the_race_was_agreed_is_one_person(both, mail):
    w = both
    once = join(w["sam"], w, race_id=w["race"].id, name="Ann", email="ann@example.org")
    su = accepted(w["mine"], user=w["user"])
    for days in (0, 3, 4):
        after(days)
    link = {"signup_id": su.id, "target": w["t"].key, "token": season.rsvp_token(su.id, w["t"].key)}
    assert asks(mail) == [] and views(w, link, su) == {"in"}
    assert reply(link, "in").status_code == 200 and views(w, link, su) == {"in"}
    mail.clear()
    for _ in range(2):
        assert reply(link, "out").status_code == 200
    once.refresh_from_db()
    assert once.status == "withdrawn" and views(w, link, su) == {"out"}
    assert len(to(mail, "sam@example.org")) == 1 and board_spots() == {"Crew": 1}


def test_withdrawing_the_one_race_leaves_an_earlier_no_as_it_was(both, mail):
    w = both
    su = accepted(w["mine"], user=w["user"])
    after(0)
    link = link_in(asks(mail)[0])
    reply(link, "out")
    once = join(w["sam"], w, race_id=w["race"].id, name="Ann", email="ann@example.org")
    mail.clear()
    assert call(w["ann"], "post", f"/api/crew/my/signups/{once.id}/withdraw").status_code == 200
    assert views(w, link, su) == {"out"} and board_spots() == {"Crew": 1} and len(to(mail, "sam@example.org")) == 1


# ---- marking someone out who was accepted for one race -------------------------------------------------------------------------
def mark(sam, su, t, status, **more):
    return call(sam, "post", f"/api/crew/skipper/signups/{su.id}/targets/{t.key}", {"status": status, "boat_id": su.boat_id, **more})


@pytest.mark.parametrize("through", ["an automatic opening", "a posted opening", "no opening"])
def test_marking_a_one_race_sailor_out_frees_their_place(week, mail, through):
    sam, m, t, u = sign_in("sam"), week["mine"], week["t"], signed_up_as_ann()
    after(-1)
    if through == "a posted opening":
        p = post(sam, m, race_id=week["race"].id, role="Bow")["id"]
    else:
        p = CrewPosting.objects.get().id
    kw = {"race_id": week["race"].id} if through == "no opening" else {"posting_id": p}
    su = join(sam, week, name="Ann", email="ann@example.org", **kw) if through == "no opening" else CrewSignup.objects.get(
        pk=signup(client(), name="Ann", email="ann@example.org", **kw).json()["id"])
    respond(sam, su.id)
    su.refresh_from_db()
    role = "Bow" if through == "a posted opening" else "Crew"
    assert board_spots() == {}
    for _ in range(2):
        for status, n in (("out", 0), ("in", 1)):
            assert mark(sam, su, t, status).status_code == 200
            row = race_row(sam, week, t)
            assert row["in_count"] == n and board_spots() == ({} if n else {role: 1})
            assert [(o["filled"], o["spots"]) for o in row["openings"] if o["role"] == role] == [(n, 1)]
    mark(sam, su, t, "out")
    ann = sign_in("ann")
    assert my_signups(ann)[su.id]["marked_out"] is True and u                                # the sailor can see it
    bob = signup(client(), email="bob@example.org", race_id=week["race"].id, boat_id=m.id).json()["id"]
    assert respond(sam, bob).status_code == 200 and board_spots() == {}                      # and the place can be given away
    assert mark(sam, su, t, "in").json()["code"] == "opening_full" and race_row(sam, week, t)["in_count"] == 1
    assert mark(sam, su, t, "in", over=True).status_code == 200 and race_row(sam, week, t)["in_count"] == 2 and board_spots() == {}


def test_accepting_someone_again_puts_them_back_in(week, mail):
    sam, t = sign_in("sam"), week["t"]
    su = join(sam, week, race_id=week["race"].id)
    mark(sam, su, t, "out")
    respond(sam, su.id, "declined")
    assert respond(sam, su.id).status_code == 200 and race_row(sam, week, t)["in_count"] == 1


# ---- a cancellation email that did not go ----------------------------------------------------------------------------------------
@pytest.fixture
def flaky(mail, monkeypatch):  # noqa: F811
    """Addresses in this set cannot be reached."""
    down, works = set(), alerts.send_mail
    monkeypatch.setattr(alerts, "send_mail", lambda a, s, b: a not in down and works(a, s, b))
    return down


def unsent(sam, boat):
    return next(b["unsent"] for b in call(sam, "get", "/api/crew/skipper/overview").json()["boats"] if b["id"] == boat.id)


def retry(c, boat):
    return call(c, "post", f"/api/crew/skipper/boats/{boat.id}/notices/retry")


@pytest.fixture(params=["race", "event"])
def something(request, world):  # noqa: F811
    return world["race"] if request.param == "race" else outside()


def test_only_those_a_cancellation_did_not_reach_are_sent_it_again(world, mail, flaky, something):
    sam, m = sign_in("sam"), world["mine"]
    accepted(m, **key(something)), accepted(m), accepted(m, "Bob", **key(something))
    flaky.add("ann@example.org")
    url = f"/api/crew/skipper/boats/{m.id}/" + ("races" if isinstance(something, Race) else f"events/{something.id}")
    body = {"race_ids": [something.id], "racing": False} if isinstance(something, Race) else {"entered": False}
    r = call(sam, "post", url, {**body, "note": "No wind"}).json()
    assert (r["notified"], r["failed"]) == (1, 1) and unsent(sam, m) == 1
    r = call(sam, "post", url, body).json()
    assert (r["notified"], r["failed"]) == (0, 0)                                            # saying it again sends nothing
    assert retry(sam, m).json() == {"notified": 0, "failed": 1} and unsent(sam, m) == 1       # still down
    flaky.clear(), mail.clear()
    assert retry(sam, m).json() == {"notified": 1, "failed": 0}
    assert [a for a, _, b in mail if "No wind" in b] == ["ann@example.org"] and len(mail) == 1
    assert retry(sam, m).json() == {"notified": 0, "failed": 0} and len(mail) == 1 and unsent(sam, m) == 0


@pytest.mark.parametrize("meanwhile", ["the boat is back", "the sailor left", "the race is over"])
def test_a_notice_that_is_no_longer_true_is_not_sent(world, mail, flaky, something, meanwhile):
    sam, m = sign_in("sam"), world["mine"]
    su = accepted(m, **key(something))
    flaky.add("ann@example.org")
    assert sail(sam, m, something, False)["failed"] == 1
    if meanwhile == "the boat is back":
        flaky.clear()
        sail(sam, m, something, True)
    elif meanwhile == "the sailor left":
        CrewSignup.objects.filter(pk=su.pk).update(status="withdrawn")
    else:
        Race.objects.update(date=TODAY - timedelta(days=1)), OutsideEvent.objects.update(date=TODAY - timedelta(days=1))
    flaky.clear(), mail.clear()
    assert unsent(sam, m) == 0 and retry(sam, m).json() == {"notified": 0, "failed": 0} and mail == []


def test_nobody_to_tell_is_not_a_failure(world, mail, flaky, something):
    sam, m = sign_in("sam"), world["mine"]
    sail(sam, m, something, True)
    assert {k: v for k, v in sail(sam, m, something, False).items() if k in ("notified", "failed")} == {"notified": 0, "failed": 0}


def test_waiting_sailors_still_hear_nothing_about_a_cancellation(world, mail, something):
    """Whether they should is for the club to decide. Until then this stays as it was."""
    sam, m = sign_in("sam"), world["mine"]
    signup(client(), boat_id=m.id, **key(something))
    sail(sam, m, something, True)
    mail.clear()
    assert sail(sam, m, something, False)["notified"] == 0 and mail == []


def test_only_the_boats_own_skipper_can_send_notices_again(world, mail):
    make_user("cathy", "crew")
    assert retry(sign_in("olly"), world["mine"]).status_code == 404
    assert retry(sign_in("cathy"), world["mine"]).status_code == 403
    assert retry(client(), world["mine"]).status_code == 401
