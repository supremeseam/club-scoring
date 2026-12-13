"""The narrower committee logins: a viewer changes nothing, a scorer only scores races that already exist."""
import pytest
from django.core.management import call_command
from django.test import RequestFactory
from ninja.errors import HttpError

from accounts.cognito import _role_for
from api import permissions
from django.contrib.auth.models import User

pytestmark = pytest.mark.django_db


def allowed(role, method, path):
    request = getattr(RequestFactory(), method.lower())(f"/api/manage{path}")
    try:
        permissions.check(role, request)
    except HttpError:
        return False
    return True


WRITES = [("POST", "/boats"), ("PUT", "/boats/1"), ("POST", "/boats/1/ratings"), ("DELETE", "/ratings/1"),
          ("POST", "/boats/import"), ("POST", "/series"), ("PUT", "/series/1"), ("PUT", "/series/1/entries"),
          ("POST", "/series/1/races"), ("POST", "/series/1/clone"), ("POST", "/single-races"),
          ("POST", "/courses"), ("DELETE", "/marks/1"), ("POST", "/fleets"), ("POST", "/series/1/payments"),
          ("POST", "/races/1/protests"), ("POST", "/crew/skippers")]
SCORING = [("PUT", "/races/1"), ("PUT", "/races/1/starts"), ("PUT", "/starts/1/finishes"),
           ("DELETE", "/finishes/1"), ("POST", "/starts/1/reresolve"), ("POST", "/starts/1/move-boat"),
           ("DELETE", "/starts/1/boats/2"), ("POST", "/series/1/entries/add")]


@pytest.mark.parametrize("method,path", WRITES + SCORING)
def test_a_viewer_may_not_write_anything(method, path):
    assert not allowed("viewer", method, path)
    assert allowed("rc", method, path)


def test_viewer_reads_and_scorer_scores_but_creates_nothing():
    assert allowed("viewer", "GET", "/boats") and allowed("viewer", "GET", "/crew/skippers")
    assert all(allowed("scorer", m, p) for m, p in SCORING)
    assert not any(allowed("scorer", m, p) for m, p in WRITES)
    assert allowed("scorer", "GET", "/boats") and not allowed("scorer", "GET", "/crew/skippers")


def test_roles_come_from_groups_and_the_fuller_group_wins(settings):
    settings.COGNITO_RC_GROUPS = ["admins", "race-committee"]
    user = User.objects.create(username="x")
    assert _role_for(user, ["read-only"]) == "viewer"
    assert _role_for(user, ["race-scorer", "read-only"]) == "scorer"
    assert _role_for(user, ["race-scorer", "race-committee"]) == "rc"
    assert _role_for(user, ["member-admins"]) == "crew"


def test_several_groups_add_up():
    assert not allowed("scorer", "GET", "/crew/skippers")
    request = RequestFactory().get("/api/manage/crew/skippers")
    permissions.check("scorer", request, also_viewer=True)              # scorer and read-only: may also look
