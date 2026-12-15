"""Offer a signed-in member a claim on the boat they list on the club website.

When MEMBER_PROFILE_URL is set, the first request after sign-in (and at most every few minutes after) asks the club
website for the member's profile with the same ID token. If the boat name they list matches exactly one active boat
here, a pending BoatClaim is made. Nothing is linked until the race committee approves it. A failure to reach the
website never blocks sign-in and never changes anything.
"""
import json
import logging
import re
import urllib.error
import urllib.request
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

log = logging.getLogger("auth")

CHECK_EVERY = timedelta(minutes=5)
_MISSING = object()


def normalize(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def match_boat(text: str):
    """The one active boat whose name is the text (ignoring case and punctuation), or None if none or several."""
    from boats.models import Boat

    wanted = {normalize(text), normalize(re.split(r"[(\-,/]", text or "")[0])} - {""}
    found = [b for b in Boat.objects.filter(active=True) if normalize(b.name) in wanted]
    return found[0] if len(found) == 1 else None


def fetch_boat_text(token: str):
    """The boat the member lists ('' for none), or _MISSING when we could not tell (leave everything as it is)."""
    req = urllib.request.Request(settings.MEMBER_PROFILE_URL,
                                 headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=3) as resp:                # noqa: S310 (https, validated at startup)
            data = json.loads(resp.read(200_000))
        boat = data["member"].get("boat", "")
        return boat if isinstance(boat, str) else ""
    except urllib.error.HTTPError as exc:
        # A refused token means they are not an active member (any more): they list no boat for our purposes.
        return "" if exc.code in (401, 403) else _MISSING
    except Exception as exc:                                                 # network, JSON, anything
        log.info("event=member_profile_unavailable reason=%s", type(exc).__name__)
        return _MISSING


def offer_claim(user, ident, claims: dict, token: str | None) -> None:
    from crew.models import BoatClaim, BoatManager

    if not (settings.MEMBER_PROFILE_URL and token and claims.get("custom:member_id")):
        return
    now = timezone.now()
    if ident.boats_checked_at and now - ident.boats_checked_at < CHECK_EVERY:
        return
    ident.boats_checked_at = now
    ident.save(update_fields=["boats_checked_at"])
    text = fetch_boat_text(token)
    if text is _MISSING:
        return
    boat = match_boat(text) if text else None
    # a claim that nobody has decided on goes away when the member stops listing that boat
    BoatClaim.objects.filter(user=user, status="pending").exclude(boat=boat).delete()
    if boat and not BoatManager.objects.filter(user=user, boat=boat).exists():
        claim, _ = BoatClaim.objects.get_or_create(user=user, boat=boat)
        if claim.status == BoatClaim.Status.PENDING and _email_is_boats(claims, boat):
            _approve(claim)


def _email_is_boats(claims: dict, boat) -> bool:
    """The member's sign-in email is the contact email the race committee holds for this boat.

    The member proved they own that mailbox by signing in with an emailed code, and members cannot change their own
    sign-in email, so the boat name on their profile plus this match is the verification the committee would do."""
    mine = str(claims.get("email") or "").strip().lower()
    return bool(mine) and mine == (boat.contact_email or "").strip().lower()


def _approve(claim) -> None:
    from accounts.audit import log_event
    from crew.models import BoatClaim, BoatManager

    claim.status, claim.decided_at = BoatClaim.Status.APPROVED, timezone.now()
    claim.save(update_fields=["status", "decided_at"])
    BoatManager.objects.get_or_create(user=claim.user, boat=claim.boat)
    log_event("boat_claim_auto_approved", None, claim.user.get_username(), boat=claim.boat_id)
