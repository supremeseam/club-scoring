"""Season recruits fill open spots; whole-series selection; cancelling a race tells the crew."""
from datetime import date, timedelta

import pytest

from boats.models import Fleet
from crew import alerts, season
from crew.models import CrewAlertBoat, BoatRaceChoice, CrewAlert, CrewPosting, CrewRaceStatus, CrewSignup
from racing.models import Race

from .test_crew import call, client, make_user, sign_in, world  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def mail(settings, monkeypatch):
    settings.CREW_MAIL_FROM = "Crew <crew@example.org>"
    settings.PUBLIC_URL = "https://club.example.org/results"
    sent = []
    monkeypatch.setattr(alerts, "send_mail", lambda to, subject, body: sent.append((to, subject, body)) or True)
    monkeypatch.setattr(alerts, "notify_posting_later", lambda p: alerts.notify_posting(p.pk))
    monkeypatch.setattr(alerts, "notify_postings_later", lambda ps: alerts.notify_postings([p.pk for p in ps]))
    return sent


def series_of(world, n=3, entered=True):
    ser = world["race"].series
    races = [world["race"]]
    for i in range(2, n + 1):
        races.append(Race.objects.create(series=ser, number=i, date=date.today() + timedelta(days=3 + 7 * (i - 1))))
    for i, r in enumerate(races):
        r.date = date.today() + timedelta(days=3 + 7 * i)
        r.save()
    if entered:
        ser.entries.get_or_create(boat=world["mine"], defaults={"fleet": Fleet.objects.get_or_create(name="F")[0]})
    return ser, races


def respond(c, su, status):
    return call(c, "post", f"/api/crew/skipper/signups/{su.id}/respond", {"status": status})


def test_a_season_recruit_fills_an_open_spot_for_a_race_and_for_any_race(world):
    ser, races = series_of(world)
    race_post = CrewPosting.objects.create(boat=world["mine"], race=races[0], role="Trimmer", spots=2)
    any_post = CrewPosting.objects.create(boat=world["mine"], role="Bow", spots=1)
    su = CrewSignup.objects.create(boat=world["mine"], name="Ann", email="ann@example.org")        # for the whole season
    c = sign_in("sam")
    board = lambda: {p["id"]: p["spots"] for b in client().get("/api/crew/board").json()["boats"] for p in b["postings"]}
    assert board() == {race_post.id: 2, any_post.id: 1}                                               # pending fills nothing
    assert respond(c, su, "accepted").status_code == 200
    ov = {p["id"]: p["filled"] for p in call(c, "get", "/api/crew/skipper/overview").json()["boats"][0]["postings"]}
    assert ov[race_post.id] == 1 and ov[any_post.id] == 1
    assert board() == {race_post.id: 1}                                                               # any-race spot is full


def test_a_recruit_does_not_fill_an_opening_posted_after_they_joined_or_one_they_are_out_for(world):
    ser, races = series_of(world)
    su = CrewSignup.objects.create(boat=world["mine"], name="Ann", email="ann@example.org")
    c = sign_in("sam")
    respond(c, su, "accepted")
    later = CrewPosting.objects.create(boat=world["mine"], race=races[0], role="Trimmer", spots=1)   # newer than the recruit
    ov = lambda: {p["id"]: p["filled"] for p in call(c, "get", "/api/crew/skipper/overview").json()["boats"][0]["postings"]}
    assert ov()[later.id] == 0
    # and an opening older than the recruit is not filled by a recruit who is out for that race
    older = CrewPosting.objects.create(boat=world["mine"], race=races[1], role="Bow", spots=1)
    CrewPosting.objects.filter(pk=older.pk).update(created_at=su.created_at - timedelta(days=1))
    assert ov()[older.id] == 1
    CrewRaceStatus.objects.create(signup=su, race=races[1], status="out")
    assert ov()[older.id] == 0


def test_two_recruits_two_openings_each_counted_once(world):
    ser, races = series_of(world)
    a = CrewPosting.objects.create(boat=world["mine"], race=races[0], role="A", spots=1)
    b = CrewPosting.objects.create(boat=world["mine"], race=races[0], role="B", spots=1)
    sus = [CrewSignup.objects.create(boat=world["mine"], name=n, email=f"{n}@example.org") for n in ("ann", "bo", "cy")]
    c = sign_in("sam")
    for su in sus:
        respond(c, su, "accepted")
    ov = {p["id"]: p["filled"] for p in call(c, "get", "/api/crew/skipper/overview").json()["boats"][0]["postings"]}
    assert ov == {a.id: 1, b.id: 1}                                                                   # third recruit has no spot


def test_races_are_listed_by_series_and_a_whole_series_can_be_cancelled_and_restored(world, mail):
    ser, races = series_of(world)
    ann = CrewSignup.objects.create(boat=world["mine"], name="Ann", email="ann@example.org", status="accepted")
    c, boat = sign_in("sam"), world["mine"]
    groups = call(c, "get", f"/api/crew/skipper/boats/{boat.id}/races").json()
    assert len(groups) == 1 and groups[0]["entered"] and [r["racing"] for r in groups[0]["races"]] == [True] * 3
    ids = [r.id for r in races]
    out = call(c, "post", f"/api/crew/skipper/boats/{boat.id}/races", {"race_ids": ids[1:], "racing": False, "note": "Rudder repair"})
    assert out.status_code == 200 and out.json() == {"changed": 2, "notified": 1, "failed": 0}
    to, subject, body = mail[-1]
    assert to == "ann@example.org" and "not racing" in subject and "Rudder repair" in body and body.count("  - ") == 2
    assert [t.obj.pk for t in season.targets_for(boat)] == [ids[0]]
    # cancelling again changes nothing and emails nobody
    again = call(c, "post", f"/api/crew/skipper/boats/{boat.id}/races", {"race_ids": ids[1:], "racing": False})
    assert again.json() == {"changed": 0, "notified": 0, "failed": 0}
    back = call(c, "post", f"/api/crew/skipper/boats/{boat.id}/races", {"race_ids": ids, "racing": True})
    assert back.json() == {"changed": 2, "notified": 1, "failed": 0} and "racing after all" in mail[-1][1]
    assert not BoatRaceChoice.objects.exists()                                                       # back to the default
    assert ann


def test_cancelling_closes_openings_and_skips_crew_who_already_said_no(world, mail):
    ser, races = series_of(world)
    ann = CrewSignup.objects.create(boat=world["mine"], name="Ann", email="ann@example.org", status="accepted")
    CrewSignup.objects.create(boat=world["mine"], name="Bo", email="bo@example.org", status="accepted")
    CrewRaceStatus.objects.create(signup=ann, race=races[0], status="out")
    post = CrewPosting.objects.create(boat=world["mine"], race=races[0], role="Trimmer", spots=1)
    c = sign_in("sam")
    out = call(c, "post", f"/api/crew/skipper/boats/{world['mine'].id}/races", {"race_ids": [races[0].id], "racing": False}).json()
    assert out["notified"] == 1 and mail[-1][0] == "bo@example.org"
    assert CrewPosting.objects.get(pk=post.pk).is_open is False


def test_a_boat_can_add_a_race_it_is_not_entered_in_and_only_the_skipper_decides(world, mail):
    ser, races = series_of(world, entered=False)
    c, boat = sign_in("sam"), world["mine"]
    assert not season.targets_for(boat)
    assert call(c, "post", f"/api/crew/skipper/boats/{boat.id}/races", {"race_ids": [races[1].id], "racing": True}).json()["changed"] == 1
    assert [t.obj.pk for t in season.targets_for(boat)] == [races[1].id]
    olly = sign_in("olly")
    assert call(olly, "get", f"/api/crew/skipper/boats/{boat.id}/races").status_code == 404
    assert call(olly, "post", f"/api/crew/skipper/boats/{boat.id}/races", {"race_ids": [races[0].id], "racing": True}).status_code == 404
    assert call(c, "post", f"/api/crew/skipper/boats/{boat.id}/races", {"race_ids": [99999], "racing": True}).status_code == 404


def test_one_opening_per_race_for_a_whole_series_with_one_batched_alert(world, mail):
    ser, races = series_of(world)
    CrewAlertBoat.objects.create(alert=CrewAlert.objects.create(email="sub@example.org", confirmed=True, active=True), boat=world["mine"])
    CrewAlertBoat.objects.create(alert=CrewAlert.objects.create(email="busy@example.org", confirmed=True, active=True), boat=world["mine"])
    CrewSignup.objects.create(race=races[1], name="Busy", email="busy@example.org", status="pending")  # already on race 2
    c, boat = sign_in("sam"), world["mine"]
    r = call(c, "post", f"/api/crew/skipper/boats/{boat.id}/postings", {"series_id": ser.id, "role": "Trimmer", "spots": 1})
    assert r.status_code == 200 and r.json()["created"] == 3
    assert CrewPosting.objects.filter(boat=boat).count() == 3
    to_sub = [m for m in mail if m[0] == "sub@example.org"]
    assert len(to_sub) == 1 and "3 races" in to_sub[0][1]                                             # one email, not three
    to_busy = [m for m in mail if m[0] == "busy@example.org"]
    assert len(to_busy) == 1 and "2 races" in to_busy[0][1]                                           # race 2 left out for them
    # cancelling one race of the series leaves it out of a later series posting
    call(c, "post", f"/api/crew/skipper/boats/{boat.id}/races", {"race_ids": [races[2].id], "racing": False})
    r2 = call(c, "post", f"/api/crew/skipper/boats/{boat.id}/postings", {"series_id": ser.id, "role": "Bow", "spots": 1})
    assert r2.json()["created"] == 2


# ---- crew size: open spots follow who is aboard ----------------------------------------------------------------
def regulars(boat, n):
    return [CrewSignup.objects.create(boat=boat, name=f"C{i}", email=f"c{i}@example.org", status="accepted") for i in range(n)]


def board_spots(race=None):
    posts = [p for b in client().get("/api/crew/board").json()["boats"] for p in b["postings"]]
    return {p["race_id"]: p["spots"] for p in posts}


def info(c, boat, size):
    r = call(c, "put", f"/api/crew/skipper/boats/{boat.id}/info", {"crew_size": size})
    assert r.status_code == 200, r.content


def test_spots_follow_who_is_aboard(world, mail):
    ser, races = series_of(world)                       # races in 3, 10 and 17 days; all are posted
    boat = world["mine"]
    people = regulars(boat, 5)
    c = sign_in("sam")
    info(c, boat, 7)                                    # seven aboard: the skipper plus six
    r1 = races[0].id
    assert board_spots() == {r1: 1, races[1].id: 1, races[2].id: 1}                  # 7 - skipper - 5 regulars = 1
    # the skipper marks one regular out: two spots
    assert call(c, "post", f"/api/crew/skipper/signups/{people[0].id}/targets/race-{r1}", {"status": "out"}).status_code == 200
    assert board_spots()[r1] == 2 and board_spots()[races[1].id] == 1                # only that race changes
    call(client(), "post", "/api/crew/rsvp/answer", {"signup_id": people[1].id, "target": f"race-{r1}",
                                                      "token": season.rsvp_token(people[1].id, f"race-{r1}"), "status": "out"})
    assert board_spots()[r1] == 3                       # 7 - 1 - 3 aboard
    # a sixth regular is recruited: one fewer
    CrewSignup.objects.create(boat=boat, name="New", email="new@example.org")
    new = CrewSignup.objects.get(email="new@example.org")
    assert respond(c, new, "accepted").status_code == 200
    assert board_spots()[r1] == 2
    # a regular comes back: another spot goes
    call(c, "post", f"/api/crew/skipper/signups/{people[0].id}/targets/race-{r1}", {"status": "in"})
    assert board_spots()[r1] == 1


def test_windy_day_takes_more_aboard_and_only_that_race(world, mail):
    ser, races = series_of(world)
    boat = world["mine"]
    regulars(boat, 6)                                   # a full boat of seven
    c = sign_in("sam")
    info(c, boat, 7)
    assert races[0].id not in board_spots()             # nothing open
    r = call(c, "post", f"/api/crew/skipper/boats/{boat.id}/targets/race-{races[0].id}/size", {"size": 9})
    assert r.status_code == 200
    assert board_spots()[races[0].id] == 2 and races[1].id not in board_spots()
    roster = call(c, "get", f"/api/crew/skipper/boats/{boat.id}/roster").json()["races"]
    assert (roster[0]["size"], roster[0]["usual_size"], roster[1]["size"]) == (9, 7, 7)
    call(c, "post", f"/api/crew/skipper/boats/{boat.id}/targets/race-{races[0].id}/size", {"size": None})
    assert races[0].id not in board_spots()


def test_spots_are_posted_for_the_whole_season_and_alert_once(world, mail):
    ser, races = series_of(world, n=4)                  # races in 3, 10, 17 and 24 days
    CrewAlertBoat.objects.create(alert=CrewAlert.objects.create(email="sub@example.org", confirmed=True, active=True), boat=world["mine"])
    boat = world["mine"]
    regulars(boat, 2)
    c = sign_in("sam")
    info(c, boat, 7)
    assert CrewPosting.objects.filter(boat=boat, auto=True).count() == 4
    posts = CrewPosting.objects.filter(boat=boat, auto=True)
    assert all(p.spots == 4 for p in posts)
    sub = [m for m in mail if m[0] == "sub@example.org"]
    assert len(sub) == 1 and "4 races" in sub[0][1]
    season.run_reminders(date.today())
    assert len([m for m in mail if m[0] == "sub@example.org"]) == 1                 # not again


def test_no_crew_size_means_no_automatic_openings(world, mail):
    ser, races = series_of(world)
    regulars(world["mine"], 2)
    season.run_reminders(date.today())
    assert not CrewPosting.objects.filter(auto=True).exists()


def test_a_full_boat_closes_the_automatic_opening_and_reopening_alerts_again(world, mail):
    ser, races = series_of(world)
    boat = world["mine"]
    people = regulars(boat, 5)
    CrewAlertBoat.objects.create(alert=CrewAlert.objects.create(email="sub@example.org", confirmed=True, active=True), boat=world["mine"])
    c = sign_in("sam")
    info(c, boat, 7)                                    # one spot open for each race
    first = len([m for m in mail if m[0] == "sub@example.org"])
    assert first == 1
    new = CrewSignup.objects.create(boat=boat, name="New", email="new@example.org")
    respond(c, new, "accepted")                          # now six regulars + skipper = seven: closed
    assert races[0].id not in board_spots()
    assert not CrewPosting.objects.get(boat=boat, race=races[0], auto=True).is_open
    call(c, "post", f"/api/crew/skipper/signups/{new.id}/targets/race-{races[0].id}", {"status": "out"})
    assert board_spots()[races[0].id] == 1
    assert len([m for m in mail if m[0] == "sub@example.org"]) == first + 1         # told again that a spot opened


def test_a_big_selection_across_series_saves_in_one_request(world):
    ser, races = series_of(world, n=80, entered=False)
    c = sign_in("sam")
    ids = [r.id for r in races]
    out = call(c, "post", f"/api/crew/skipper/boats/{world['mine'].id}/races", {"race_ids": ids, "racing": True})
    assert out.status_code == 200 and out.json()["changed"] == 80


def test_season_crew_can_decline_a_race_themselves_and_it_opens_a_spot(world, mail):
    ser, races = series_of(world)
    from crew.models import BoatCrewInfo
    BoatCrewInfo.objects.update_or_create(boat=world["mine"], defaults={"crew_size": 3})
    cu = make_user("casey", "crew")
    su = CrewSignup.objects.create(boat=world["mine"], name="Casey", email="casey@example.org", user=cu, status="accepted")
    season.sync_openings(world["mine"])
    assert CrewPosting.objects.get(boat=world["mine"], race=races[0]).spots == 1          # skipper + Casey + 1 open
    c = sign_in("casey")
    rows = call(c, "get", f"/api/crew/my/signups/{su.id}/races").json()
    assert [r["status"] for r in rows] == ["in"] * 3
    out = call(c, "post", f"/api/crew/my/signups/{su.id}/races/{rows[0]['key']}", {"status": "out"})
    assert out.status_code == 200
    assert CrewPosting.objects.get(boat=world["mine"], race=races[0]).spots == 2
    assert call(c, "get", f"/api/crew/my/signups/{su.id}/races").json()[0]["status"] == "out"
    call(c, "post", f"/api/crew/my/signups/{su.id}/races/{rows[0]['key']}", {"status": "in"})
    assert CrewPosting.objects.get(boat=world["mine"], race=races[0]).spots == 1
    make_user("dana", "crew")
    assert call(sign_in("dana"), "get", f"/api/crew/my/signups/{su.id}/races").status_code == 404
    assert client().get(f"/api/crew/my/signups/{su.id}/races").status_code == 401


def test_a_signup_made_signed_out_shows_up_once_the_same_email_signs_in(world):
    cu = make_user("casey", "crew")
    cu.email = "Casey@Example.org"
    cu.save()
    su = CrewSignup.objects.create(boat=world["mine"], name="Casey", email="casey@example.org", status="accepted")
    c = sign_in("casey")
    rows = call(c, "get", "/api/crew/my/signups").json()
    assert [r["id"] for r in rows] == [su.id]
    again = call(c, "post", "/api/crew/signups", {"name": "Casey", "email": "casey@example.org", "boat_id": world["mine"].id, "acknowledged": True})
    assert again.status_code == 409 and "Your requests" in again.json()["detail"]


def test_a_skipper_can_accept_a_sailor_open_to_any_boat_onto_their_boat(world):
    CrewPosting.objects.create(boat=world["mine"], role="Crew", spots=1)
    su = CrewSignup.objects.create(name="Brianna", email="b@example.org")                 # any boat, any race
    c = sign_in("sam")
    seen = call(c, "get", "/api/crew/skipper/signups").json()
    assert [x["id"] for x in seen] == [su.id]
    assert call(c, "post", f"/api/crew/skipper/signups/{su.id}/respond", {"status": "accepted"}).status_code == 200
    su.refresh_from_db()
    assert su.status == "accepted" and su.boat_id == world["mine"].id
    make_user("zed", "skipper", [world["other"]])
    assert call(sign_in("zed"), "post", f"/api/crew/skipper/signups/{su.id}/respond", {"status": "accepted"}).status_code == 404


def test_season_crew_can_leave_the_boat_and_become_available_again(world, mail):
    cu = make_user("casey", "crew")
    su = CrewSignup.objects.create(boat=world["mine"], name="Casey", email="casey@example.org", user=cu, status="accepted")
    c = sign_in("casey")
    assert call(c, "post", f"/api/crew/my/signups/{su.id}/leave").status_code == 200
    su.refresh_from_db()
    assert su.boat_id is None and su.status == "pending"
    assert call(c, "post", f"/api/crew/my/signups/{su.id}/leave").status_code == 404           # no longer on a boat
    CrewPosting.objects.create(boat=world["other"], role="Crew", spots=1)
    assert [x["id"] for x in call(sign_in("olly"), "get", "/api/crew/skipper/signups").json()] == [su.id]


def test_the_race_list_counts_sailors_open_to_any_race(world):
    CrewSignup.objects.create(name="Any", email="any@example.org")
    CrewSignup.objects.create(name="This", email="this@example.org", race=world["race"])
    board = client().get("/api/crew/board").json()
    assert board["open_to_any"] == 1
    assert [r["volunteers"] for r in board["races"]] == [2]


def test_a_series_signup_counts_aboard_for_that_series_only(world, mail):
    from racing.models import Series
    ser, races = series_of(world)
    other = Series.objects.create(name="Fall Series", season=2026, status="active")
    far = Race.objects.create(series=other, number=1, date=date.today() + timedelta(days=5))
    season.set_racing(world["mine"], [far], True)
    c = sign_in("sam")
    info(c, world["mine"], 4)
    pub = client()
    r = call(pub, "post", "/api/crew/signups", {"name": "Sid", "email": "sid@example.org", "boat_id": world["mine"].id, "series_id": ser.id, "acknowledged": True})
    assert r.status_code == 200, r.content
    again = call(pub, "post", "/api/crew/signups", {"name": "Sid", "email": "sid@example.org", "boat_id": world["mine"].id, "series_id": ser.id, "acknowledged": True})
    assert again.status_code == 409
    su = CrewSignup.objects.get(email="sid@example.org")
    assert su.series_id == ser.id and su.race_id is None
    assert call(c, "get", "/api/crew/skipper/signups").json()[0]["race"] == f"{ser.name} (whole series)"
    assert respond(c, su, "accepted").status_code == 200
    spots = board_spots()
    assert [spots[x.id] for x in races] == [2, 2, 2]          # 4 - skipper - Sid
    assert spots[far.id] == 3                                  # Sid is not on the other series
    assert call(c, "get", f"/api/crew/skipper/boats/{world['mine'].id}/roster").status_code == 200


def test_a_request_for_a_boat_nobody_has_claimed_waits_and_the_contact_is_told_once(world, mail):
    from boats.models import Boat
    ghost = Boat.objects.create(name="Gumbercules", sail_number="99", contact_email="skip@example.org", is_member=True)
    pub = client()
    for n in (1, 2):
        r = call(pub, "post", "/api/crew/signups", {"name": f"Sailor {n}", "email": f"s{n}@example.org", "boat_id": ghost.id, "acknowledged": True})
        assert r.status_code == 200, r.content
    told = [m for m in mail if m[0] == "skip@example.org"]
    assert len(told) == 1 and "Gumbercules" in told[0][1] and "s1@example.org" not in told[0][2]
    assert CrewSignup.objects.filter(boat=ghost).count() == 2
    assert client().get("/api/crew/options").json()["all_boats"]
