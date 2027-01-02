"""Coming back after the place was given away, leaving for good, pages from before "rev", and cancellation emails that wait
until they can be sent."""
import pytest

from crew import season
from crew.models import BoatCrewInfo, BoatManager, CrewPosting, CrewRaceStatus, CrewSignup, UnsentNotice

from .test_crew import call, client, make_user, sign_in, signup, world  # noqa: F401
from .test_crew_attendance import (flaky, link_in, mark, my_answer, my_signups, race_row, reply, retry, signed_up_as_ann,  # noqa: F401
                                   unsent)
from .test_crew_changes import accepted, sail, second_race
from .test_crew_launch import board_spots, post, respond, to
from .test_crew_overlaps import after, asks, join, roster, week  # noqa: F401
from .test_crew_series import mail  # noqa: F401

pytestmark = pytest.mark.django_db


# ---- coming back after saying no ---------------------------------------------------------------------------------------
@pytest.fixture(params=[2, None], ids=["crew size", "openings by hand"])
def away(request, week, mail):  # noqa: F811
    """Ann, the one regular, was asked and is out, so her place is on the board."""
    BoatCrewInfo.objects.update(crew_size=request.param)
    week.update(sam=sign_in("sam"), su=accepted(week["mine"], user=signed_up_as_ann()))
    week["ann"] = sign_in("ann")
    after(0)
    week["link"] = link_in(asks(mail)[0])
    return week


def says(w, path, status):
    if path == "email":
        return reply(w["link"], status)
    return my_answer(w["ann"], w["su"], w["t"], status, my_signups(w["ann"])[w["su"].id]["rev"])


def replace(w, name="Bob", email="bob@example.org"):
    """Someone takes the place on the board."""
    r = signup(client(), posting_id=CrewPosting.objects.get(auto=True).id, name=name, email=email).json()
    assert respond(w["sam"], r["id"]).status_code == 200
    return CrewSignup.objects.get(pk=r["id"])


def sailing(w):
    row = race_row(w["sam"], w, w["t"])
    names = {c["signup_id"]: c["name"] for c in roster(w["sam"], w)["crew"]}
    return sorted(names[c["signup_id"]] for c in row["crew"] if c["status"] == "in")


@pytest.mark.parametrize("path", ["email", "page"])
@pytest.mark.parametrize("why", ["said no", "no answer"])
def test_a_filled_place_is_not_taken_back_without_the_skipper(away, mail, path, why):
    w = away
    says(w, path, "out") if why == "said no" else after(4)
    assert board_spots() == {"Crew": 1}
    replace(w)
    mail.clear()
    for _ in range(2):
        r = says(w, path, "in")
        assert r.status_code == 409 and r.json()["code"] == "boat_full" and "Alba" in r.json()["detail"]
        assert "not sailing" not in r.json()["detail"] and "Bob" not in r.json()["detail"]
        assert sailing(w) == ["Bob"] and board_spots() == {}
    assert len(to(mail, "sam@example.org")) == 1 and "Mark in" in mail[0][2] and len(mail) == 1      # asked once to decide
    assert next(c for c in race_row(w["sam"], w, w["t"])["crew"] if c["signup_id"] == w["su"].id)["answered_by"] == "wants"
    # the skipper may still take them, knowingly, and the same question is asked as for Accept
    r = mark(w["sam"], w["su"], w["t"], "in")
    assert r.status_code == 409 and r.json()["code"] == "opening_full" and sailing(w) == ["Bob"]
    assert mark(w["sam"], w["su"], w["t"], "in", over=True).status_code == 200
    assert sailing(w) == ["Ann", "Bob"] and board_spots() == {}
    assert says(w, path, "in").status_code == 200                                        # already aboard: nothing to ask
    assert says(w, path, "out").status_code == 200
    assert sailing(w) == ["Bob"] and board_spots() == {}                                  # the extra place does not go on the board


@pytest.mark.parametrize("path", ["email", "page"])
def test_a_place_still_free_is_taken_back(away, mail, path):
    w = away
    for _ in range(2):
        assert says(w, path, "out").status_code == 200 and board_spots() == {"Crew": 1}
        assert says(w, path, "in").status_code == 200 and board_spots() == {} and sailing(w) == ["Ann"]


def test_a_place_that_is_free_again_can_be_taken_back(away, mail):
    w = away
    says(w, "email", "out")
    bob = replace(w)
    assert says(w, "email", "in").status_code == 409
    respond(w["sam"], bob.id, "declined")
    assert says(w, "email", "in").status_code == 200 and sailing(w) == ["Ann"] and board_spots() == {}


def test_two_sailors_come_back_for_one_last_place(away, mail):
    w = away
    if season.crew_size(w["mine"]):
        BoatCrewInfo.objects.update(crew_size=3)
    cal = accepted(w["mine"], "Cal")
    after(0)
    other = link_in(next(m for m in asks(mail) if m[0] == "cal@example.org"))
    says(w, "email", "out"), reply(other, "out")
    assert board_spots() == {"Crew": 2}
    replace(w)
    assert says(w, "email", "in").status_code == 200 and reply(other, "in").status_code == 409
    assert sailing(w) == ["Ann", "Bob"] and board_spots() == {} and season.status_of(cal, w["t"]) == "out"


def test_a_race_agreed_separately_and_given_up_is_not_taken_back_over_a_replacement(away, mail):
    w = away
    says(w, "email", "out")
    replace(w, "Ann", "ann@example.org")                                                 # accepted for the race by itself
    assert says(w, "email", "in").status_code == 200 and sailing(w) == ["Ann"]           # aboard already
    assert says(w, "email", "out").status_code == 200 and board_spots() == {"Crew": 1}
    replace(w)
    assert says(w, "email", "in").status_code == 409 and sailing(w) == ["Bob"]


def test_a_one_race_sailor_who_was_replaced_needs_the_same_confirmation(week, mail):
    sam, t = sign_in("sam"), week["t"]
    week["sam"] = sam
    after(-1)
    su = replace(week, "Dee", "dee@example.org")
    assert mark(sam, su, t, "out").status_code == 200
    replace(week)
    assert mark(sam, su, t, "in").json()["code"] == "opening_full" and sailing(week) == ["Bob"]


def test_a_new_no_after_asking_to_come_back_is_a_plain_no(away, mail):
    w = away
    says(w, "email", "out"), replace(w), says(w, "email", "in")
    assert says(w, "email", "out").status_code == 200
    assert CrewRaceStatus.objects.get(signup=w["su"]).source == "crew" and board_spots() == {} and sailing(w) == ["Bob"]


# ---- leaving is for good, until they ask again -----------------------------------------------------------------------------
@pytest.mark.parametrize("first,then", [("season", "series"), ("series", "season")])
@pytest.mark.parametrize("waiting", ["pending", "declined"])
@pytest.mark.parametrize("page", ["old", "refreshed", "before rev"])
def test_a_request_left_behind_cannot_bring_a_sailor_back(week, mail, first, then, waiting, page):
    sam, mine, user = sign_in("sam"), week["mine"], signed_up_as_ann()
    su = join(sam, week, name="Ann", email="ann@example.org", **week["ways"][first])
    other = signup(client(), boat_id=mine.id, name="Ann", email="Ann@Example.org", **week["ways"][then]).json()["id"]
    elsewhere = signup(client(), boat_id=week["other"].id, name="Ann", email="ann@example.org").json()["id"]
    someone = signup(client(), boat_id=mine.id, name="Bob", email="bob@example.org").json()["id"]
    if waiting == "declined":
        respond(sam, other, "declined")
    ann = sign_in("ann")
    rev = next(x["rev"] for x in call(sam, "get", "/api/crew/skipper/signups").json() if x["id"] == other)
    assert call(ann, "post", f"/api/crew/my/signups/{su.id}/leave?rev={my_signups(ann)[su.id]['rev']}").status_code == 200
    listed = {x["id"]: x for x in call(sam, "get", "/api/crew/skipper/signups").json()}
    assert other not in listed and someone in listed and user
    mail.clear()
    r = respond(sam, other, over=True, **({} if page == "before rev" else {"rev": rev if page == "old" else my_signups(ann)[other]["rev"]}))
    assert r.status_code == 409 and mail == [] and roster(sam, week)["crew"] == []
    assert CrewSignup.objects.get(pk=elsewhere).status == "pending"                       # another boat's request is theirs to answer
    assert CrewSignup.objects.get(pk=someone).status == "pending"
    fresh = signup(client(), boat_id=mine.id, name="Ann", email="ann@example.org", **week["ways"][then]).json()["id"]
    assert respond(sam, fresh).status_code == 200 and len(roster(sam, week)["crew"]) == 1     # asking again still works


def test_leaving_keeps_a_race_agreed_by_itself(week, mail):
    sam = sign_in("sam")
    signed_up_as_ann()
    once = join(sam, week, race_id=week["race"].id, name="Ann", email="ann@example.org")
    su = join(sam, week, name="Ann", email="ann@example.org")
    assert call(sign_in("ann"), "post", f"/api/crew/my/signups/{su.id}/leave").status_code == 200
    once.refresh_from_db()
    assert once.status == "accepted"


# ---- pages from before "rev" -------------------------------------------------------------------------------------------------
@pytest.fixture
def transferred(week, mail):  # noqa: F811
    """Sam manages both boats. Ann was on Alba when his page, and hers, were loaded; she is on Brisa now."""
    sam, a, b = sign_in("sam"), week["mine"], week["other"]
    BoatManager.objects.create(user=BoatManager.objects.get(boat=a).user, boat=b)
    su = accepted(a, user=signed_up_as_ann())
    ann = sign_in("ann")
    post(sam, b, race_id=week["race"].id)
    old = my_signups(ann)[su.id]["rev"]
    call(ann, "post", f"/api/crew/my/signups/{su.id}/leave")
    week["offered"] = my_signups(ann)[su.id]["rev"]
    assert respond(sam, su.id, boat_id=b.id, rev=week["offered"]).status_code == 200
    mail.clear()
    week.update(sam=sam, ann=ann, su=su, old=old, now=my_signups(ann)[su.id]["rev"])
    return week


@pytest.mark.parametrize("rev", ["missing", "old"])
def test_a_page_about_the_old_boat_decides_nothing_about_the_new_one(transferred, mail, rev):
    w = transferred
    su, more = w["su"], {} if rev == "missing" else {"rev": w["old"]}
    q = "" if rev == "missing" else f"?rev={w['old']}"
    answers = [respond(w["sam"], su.id, s, over=False, **more) for s in ("declined", "pending", "accepted")]
    answers += [call(w["ann"], "post", f"/api/crew/my/signups/{su.id}/{do}{q}") for do in ("leave", "withdraw")]
    for r in answers:
        assert r.status_code == 409 and r.json()["code"] == "signup_changed" and "Reload" in r.json()["detail"]
    su.refresh_from_db()
    assert (su.boat, su.status) == (w["other"], "accepted") and mail == []


def test_an_old_page_cannot_accept_an_offer_it_never_showed(week, mail):
    """Loaded while the request was for Alba. It has since been offered to any boat, which one tap must not turn into Brisa."""
    sam, a, b = sign_in("sam"), week["mine"], week["other"]
    BoatManager.objects.create(user=BoatManager.objects.get(boat=a).user, boat=b)
    su = accepted(a, user=signed_up_as_ann())
    post(sam, b, race_id=week["race"].id)
    call(sign_in("ann"), "post", f"/api/crew/my/signups/{su.id}/leave")
    assert respond(sam, su.id).json()["code"] == "signup_changed"
    su.refresh_from_db()
    assert su.boat is None and su.status == "pending"


def test_an_older_page_can_still_accept_an_offer_to_any_boat(week, mail):
    su = accepted(week["mine"], user=signed_up_as_ann())
    olly = sign_in("olly")
    post(olly, week["other"], race_id=week["race"].id)
    call(sign_in("ann"), "post", f"/api/crew/my/signups/{su.id}/leave")
    assert respond(olly, su.id, boat_id=week["other"].id).status_code == 200


@pytest.mark.parametrize("do", ["declined", "leave", "withdraw"])
def test_a_current_page_still_works_after_a_move(transferred, do):
    w, su = transferred, transferred["su"]
    r = respond(w["sam"], su.id, do, rev=w["now"]) if do == "declined" else call(w["ann"], "post", f"/api/crew/my/signups/{su.id}/{do}?rev={w['now']}")
    assert r.status_code == 200


@pytest.mark.parametrize("do", ["declined", "leave", "withdraw"])
def test_an_older_page_still_works_for_someone_who_never_moved(week, mail, do):
    su = accepted(week["mine"], user=signed_up_as_ann())
    r = respond(sign_in("sam"), su.id, do) if do == "declined" else call(sign_in("ann"), "post", f"/api/crew/my/signups/{su.id}/{do}")
    assert r.status_code == 200


def test_the_withdraw_link_of_a_request_that_moved_says_so(week, mail):
    sent = signup(client(), boat_id=week["mine"].id, name="Ann", email="ann@example.org").json()
    sam, olly = sign_in("sam"), sign_in("olly")
    respond(sam, sent["id"]), signed_up_as_ann(), post(olly, week["other"], race_id=week["race"].id)
    ann = sign_in("ann")
    my_signups(ann), call(ann, "post", f"/api/crew/my/signups/{sent['id']}/leave")
    assert respond(olly, sent["id"], rev=my_signups(ann)[sent["id"]]["rev"]).status_code == 200
    token = {"token": sent["token"]}
    assert call(client(), "post", "/api/crew/signups/withdraw", token).json()["code"] == "signup_changed"
    now = call(client(), "post", "/api/crew/signups/status", token).json()["rev"]
    assert call(client(), "post", "/api/crew/signups/withdraw", {**token, "rev": now}).status_code == 200


# ---- cancellation emails that wait --------------------------------------------------------------------------------------------
def test_trying_again_while_email_is_off_loses_nothing(world, mail, flaky, settings):  # noqa: F811
    sam, m, race = sign_in("sam"), world["mine"], world["race"]
    accepted(m, race=race), accepted(m, "Bob", race=race)
    flaky.add("ann@example.org")
    assert sail(sam, m, race, False)["failed"] == 1
    flaky.clear(), mail.clear()
    on, settings.CREW_MAIL_FROM = settings.CREW_MAIL_FROM, ""
    for _ in range(2):
        r = retry(sam, m)
        assert r.status_code == 409 and r.json()["code"] == "mail_off" and "still" in r.json()["detail"]
        assert unsent(sam, m) == 1 and mail == []
    settings.CREW_MAIL_FROM = on
    assert retry(sam, m).json() == {"notified": 1, "failed": 0} and [x[0] for x in mail] == ["ann@example.org"]
    assert retry(sam, m).json() == {"notified": 0, "failed": 0} and len(mail) == 1 and unsent(sam, m) == 0


def test_stopping_half_way_through_trying_again_keeps_the_rest(world, mail, flaky, monkeypatch):  # noqa: F811
    from crew import alerts
    sam, m, race = sign_in("sam"), world["mine"], world["race"]
    people = ["Ann", "Bob", "Cal"]
    for n in people:
        accepted(m, n, race=race), flaky.add(f"{n.lower()}@example.org")
    sail(sam, m, race, False)
    flaky.clear(), mail.clear()
    works, sends = alerts.send_mail, []

    def stops(a, s, b):
        sends.append(a)
        if len(sends) == 2:
            raise KeyboardInterrupt
        return works(a, s, b)
    monkeypatch.setattr(alerts, "send_mail", stops)
    with pytest.raises(KeyboardInterrupt):
        season.retry_notices(m)
    assert unsent(sam, m) >= 1
    season.retry_notices(m)
    assert len(mail) == len({x[0] for x in mail})                             # and nobody hears twice


@pytest.mark.parametrize("order", [(2, 1), (1, 2)])
def test_deleting_another_races_sign_up_keeps_the_notice(world, mail, flaky, order):  # noqa: F811
    make_user("rita", "rc")
    sam, rita, m = sign_in("sam"), sign_in("rita"), world["mine"]
    races = {1: world["race"], 2: second_race(world)}
    sus = {n: accepted(m, race=races[n]) for n in order}
    flaky.add("ann@example.org")
    assert sail(sam, m, races[1], False)["failed"] == 1 and unsent(sam, m) == 1
    assert call(rita, "delete", f"/api/manage/crew/signups/{sus[2].id}").status_code == 200
    assert unsent(sam, m) == 1
    flaky.clear(), mail.clear()
    assert retry(sam, m).json() == {"notified": 1, "failed": 0} and len(mail) == 1


@pytest.mark.parametrize("then", ["try again", "the other goes too"])
@pytest.mark.parametrize("gone", ["single", "regular"])
@pytest.mark.parametrize("regular_joined", ["first", "second", "after the email failed"])
def test_a_notice_lasts_as_long_as_any_place_it_is_about(world, mail, flaky, then, gone, regular_joined):  # noqa: F811
    make_user("rita", "rc")
    sam, rita, m, race = sign_in("sam"), sign_in("rita"), world["mine"], world["race"]
    sail(sam, m, race, True)
    flaky.add("ann@example.org")
    sus = {}
    if regular_joined == "first":
        sus["regular"] = accepted(m)
    sus["single"] = accepted(m, race=race)
    if regular_joined == "second":
        sus["regular"] = accepted(m)
    assert sail(sam, m, race, False)["failed"] == 1
    if regular_joined == "after the email failed":
        sus["regular"] = join(sam, world, name="Ann", email="ann@example.org")
    flaky.clear(), mail.clear()

    def delete(kind):
        assert call(rita, "delete", f"/api/manage/crew/signups/{sus[kind].id}").status_code == 200
    delete(gone)
    assert unsent(sam, m) == 1
    if then == "try again":
        assert retry(sam, m).json() == {"notified": 1, "failed": 0} and len(mail) == 1
    else:                                                                                 # the last place it was about
        delete("regular" if gone == "single" else "single")
        assert retry(sam, m).json() == {"notified": 0, "failed": 0} and mail == []
    assert unsent(sam, m) == 0 and not UnsentNotice.objects.exists()
