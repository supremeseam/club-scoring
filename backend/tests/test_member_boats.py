"""A member's boat on the club website becomes a claim the race committee approves; nothing links by itself."""
import pytest
from django.core.exceptions import ImproperlyConfigured
from django.contrib.auth.models import User
from django.utils import timezone

from accounts import member_boats
from accounts.models import ExternalIdentity
from boats.models import Boat
from config.auth_config import parse_https_url
from crew.models import BoatClaim, BoatManager

from .test_cognito import cognito_mode, get, post, token  # noqa: F401  (the fixture sets up Cognito mode)

pytestmark = pytest.mark.django_db
SAM = dict(sub="sam", **{"custom:member_id": "m-1"})
BOSS = token(sub="boss", groups=["admins"])


@pytest.fixture(autouse=True)
def profile_service(settings, monkeypatch):
    settings.MEMBER_PROFILE_URL = "https://club.example.org/api/me"
    state = {"boat": "Alba", "calls": 0}

    def fake(_token):
        state["calls"] += 1
        return state["boat"]

    monkeypatch.setattr(member_boats, "fetch_boat_text", fake)
    return state


def sam_token():
    return token(**SAM)


def forget_check():
    ExternalIdentity.objects.update(boats_checked_at=None)


def test_a_matching_boat_becomes_a_pending_claim_and_links_nothing():
    Boat.objects.create(name="Alba", sail_number="12")
    sam = sam_token()
    assert get("/api/auth/me", sam).json()["role"] == "crew"
    assert BoatManager.objects.count() == 0
    claims = get("/api/crew/my/boat-claims", sam).json()
    assert [c["boat"] for c in claims] == ["Alba"]
    assert get("/api/crew/skipper/overview", sam).status_code == 403


def test_the_committee_approves_and_the_member_becomes_a_skipper():
    boat = Boat.objects.create(name="Alba", sail_number="12")
    sam = sam_token()
    get("/api/auth/me", sam)
    pending = get("/api/manage/crew/boat-claims", BOSS).json()
    assert [(c["boat"], c["email"]) for c in pending] == [("Alba", "sam@example.org")]
    assert post(f"/api/manage/crew/boat-claims/{pending[0]['id']}/approve", tok=BOSS).status_code == 200
    me = get("/api/auth/me", sam).json()
    assert me["role"] == "skipper" and me["manages_boats"] is True
    assert BoatManager.objects.filter(boat=boat).count() == 1
    assert get("/api/manage/crew/boat-claims", BOSS).json() == []


def test_a_rejected_claim_is_not_made_again():
    Boat.objects.create(name="Alba", sail_number="12")
    sam = sam_token()
    get("/api/auth/me", sam)
    claim = BoatClaim.objects.get()
    assert post(f"/api/manage/crew/boat-claims/{claim.id}/reject", tok=BOSS).status_code == 200
    forget_check()
    get("/api/auth/me", sam)
    assert BoatClaim.objects.count() == 1 and BoatClaim.objects.get().status == "rejected"
    assert get("/api/crew/my/boat-claims", sam).json() == []
    assert BoatManager.objects.count() == 0


def test_only_the_committee_decides_claims():
    Boat.objects.create(name="Alba", sail_number="12")
    sam = sam_token()
    get("/api/auth/me", sam)
    cid = BoatClaim.objects.get().id
    assert post(f"/api/manage/crew/boat-claims/{cid}/approve", tok=sam).status_code == 403
    assert post(f"/api/manage/crew/boat-claims/{cid}/approve", tok=token(sub="other")).status_code == 403
    assert post(f"/api/manage/crew/boat-claims/{cid}/approve").status_code == 401
    assert get("/api/manage/crew/boat-claims", sam).status_code == 403
    assert BoatManager.objects.count() == 0


@pytest.mark.parametrize("listed, boats", [
    ("Alba", ["Alba", "ALBA"]),                 # two boats with the same name: we cannot tell which, so no claim
    ("Nothing Like It", ["Alba"]),
    ("", ["Alba"]),
])
def test_unclear_or_missing_boats_make_no_claim(profile_service, listed, boats):
    for n, name in enumerate(boats):
        Boat.objects.create(name=name, sail_number=str(n))
    profile_service["boat"] = listed
    get("/api/auth/me", sam_token())
    assert BoatClaim.objects.count() == 0


def test_names_match_ignoring_case_punctuation_and_a_trailing_description(profile_service):
    Boat.objects.create(name="Wind Song", sail_number="7")
    Boat.objects.create(name="Inactive One", sail_number="8", active=False)
    for text in ("windsong", "WIND-SONG", "Wind Song (Catalina 30)", "Wind Song - slip B4"):
        BoatClaim.objects.all().delete()
        profile_service["boat"] = text
        forget_check()
        get("/api/auth/me", sam_token())
        assert BoatClaim.objects.get().boat.name == "Wind Song", text
    BoatClaim.objects.all().delete()
    profile_service["boat"] = "Inactive One"
    forget_check()
    get("/api/auth/me", sam_token())
    assert BoatClaim.objects.count() == 0


def test_an_unanswered_check_changes_nothing_and_a_cleared_boat_drops_the_waiting_claim(profile_service, monkeypatch):
    Boat.objects.create(name="Alba", sail_number="12")
    sam = sam_token()
    get("/api/auth/me", sam)
    assert BoatClaim.objects.count() == 1
    monkeypatch.setattr(member_boats, "fetch_boat_text", lambda _t: member_boats._MISSING)
    forget_check()
    get("/api/auth/me", sam)
    assert BoatClaim.objects.count() == 1, "the website being down must not undo anything"
    monkeypatch.setattr(member_boats, "fetch_boat_text", lambda _t: "")
    forget_check()
    get("/api/auth/me", sam)
    assert BoatClaim.objects.count() == 0


def test_the_website_is_asked_at_most_every_few_minutes(profile_service):
    Boat.objects.create(name="Alba", sail_number="12")
    sam = sam_token()
    for _ in range(4):
        get("/api/auth/me", sam)
    assert profile_service["calls"] == 1
    ExternalIdentity.objects.update(boats_checked_at=timezone.now() - member_boats.CHECK_EVERY * 2)
    get("/api/auth/me", sam)
    assert profile_service["calls"] == 2


def test_nothing_is_asked_unless_configured_or_for_a_member_token(settings, profile_service):
    Boat.objects.create(name="Alba", sail_number="12")
    get("/api/auth/me", token(sub="crew-person"))                    # no member id in this token
    assert profile_service["calls"] == 0
    settings.MEMBER_PROFILE_URL = ""
    get("/api/auth/me", sam_token())
    assert profile_service["calls"] == 0 and BoatClaim.objects.count() == 0


def test_an_existing_link_is_not_claimed_again():
    boat = Boat.objects.create(name="Alba", sail_number="12")
    sam = sam_token()
    get("/api/auth/me", sam)
    BoatClaim.objects.all().delete()
    BoatManager.objects.create(user=User.objects.get(external_identity__subject="sam"), boat=boat)
    forget_check()
    get("/api/auth/me", sam)
    assert BoatClaim.objects.count() == 0


def test_the_profile_address_must_be_https():
    assert parse_https_url("", "X") == ""
    assert parse_https_url("https://club.example.org/api/me", "X") == "https://club.example.org/api/me"
    for bad in ("http://club.example.org/api/me", "club.example.org", "https://", "ftp://x.org/a"):
        with pytest.raises(ImproperlyConfigured):
            parse_https_url(bad, "X")


# ---- the member's sign-in email is the boat's contact email: no waiting for the committee ---------------------
def test_matching_boat_name_and_contact_email_links_the_skipper_at_once():
    boat = Boat.objects.create(name="Alba", sail_number="12", contact_email="Sam@Example.org")
    sam = sam_token()
    me = get("/api/auth/me", sam).json()
    assert me["role"] == "skipper" and me["manages_boats"] is True
    assert BoatManager.objects.filter(boat=boat).count() == 1
    claim = BoatClaim.objects.get()
    assert claim.status == "approved" and claim.decided_at is not None
    assert get("/api/manage/crew/boat-claims", BOSS).json() == []
    assert get("/api/crew/skipper/overview", sam).status_code == 200


def test_a_different_contact_email_still_waits_for_the_committee():
    Boat.objects.create(name="Alba", sail_number="12", contact_email="someone.else@example.org")
    Boat.objects.create(name="Brisa", sail_number="13")                       # no contact email on file
    for listed in ("Alba", "Brisa"):
        BoatClaim.objects.all().delete()
        forget_check()
        profile = member_boats.fetch_boat_text
        member_boats.fetch_boat_text = lambda _t, listed=listed: listed
        try:
            get("/api/auth/me", sam_token())
        finally:
            member_boats.fetch_boat_text = profile
        assert BoatClaim.objects.get().status == "pending", listed
    assert BoatManager.objects.count() == 0


def test_a_rejected_claim_is_not_overridden_by_an_email_match():
    boat = Boat.objects.create(name="Alba", sail_number="12", contact_email="sam@example.org")
    from django.contrib.auth.models import User
    user = User.objects.create_user("x")
    # first sign-in links, the committee unlinks and rejects, later sign-ins must not link again
    sam = sam_token()
    get("/api/auth/me", sam)
    BoatManager.objects.all().delete()
    BoatClaim.objects.update(status="rejected")
    forget_check()
    get("/api/auth/me", sam)
    assert BoatManager.objects.count() == 0 and BoatClaim.objects.get().status == "rejected"
    assert user and boat
