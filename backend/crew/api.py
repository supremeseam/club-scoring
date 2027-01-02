"""Crew board API. Four routers, mounted with different authentication in api/api.py:

  public_router   no login (CSRF still checked on writes); every write is rate limited and has a honeypot
  crew_router     any signed-in account (skippers and committee crew too): only its own sign-ups
  skipper_router  a signed-in skipper or race committee account: only the boats the committee linked to it, crew info only
  manage_router   race committee moderation (mounted under /api/manage)
"""
import hashlib
import hmac
import json
import logging
from datetime import date, timedelta

from django.conf import settings
from django.contrib.auth import authenticate, login
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from ninja import Field, Router, Schema
from ninja.errors import HttpError

from accounts.audit import log_event
from accounts.ip import client_ip
from accounts import cognito
from accounts.cognito import require_password_mode
from accounts.models import AccountProfile, account_role
from boats.models import Boat
from racing.models import Race, Series, SeriesEntry

from . import alerts, season, spots
from .models import (BoatClaim, BoatCrewInfo, BoatManager, CrewAlert, CrewPosting, CrewRaceStatus, CrewSignup,
                     BoatEvent, CrewAlertBoat, CrewTargetSize, OutsideEvent, PublicAction, SkipperRequest, hash_token)

public_router = Router()
crew_router = Router()
skipper_router = Router()
manage_router = Router()

# public writes allowed per address per hour; for someone signed in, sign-ups count per account ("signup_user"), with a
# wider limit per address ("signup_addr") so that making more accounts does not lift it
LIMITS = {"signup": 6, "signup_user": 6, "signup_addr": 30, "skipper_req": 3, "register": 3, "alert": 5}
MAX_PENDING_PER_BOAT = 40
REPEAT_SECONDS = 30                      # an identical opening posted again this soon is the same one


# ---- helpers ------------------------------------------------------------------------------------------------
def _upcoming_races():
    return season.upcoming_races()


def _target_label(p) -> str:
    """The race or outside event a posting, sign-up or answer is about ('' for any race)."""
    if p.race_id:
        return _race_label(p.race)
    if getattr(p, "series_id", None):
        return f"{p.series.name} (whole series)"
    return p.event.label() if p.event_id else ""


def _target_date(p):
    return p.race.date if p.race_id else (p.event.date if p.event_id else None)


def _race_label(r: Race) -> str:
    return f"{r.series.name} - Race {r.number} ({r.date:%b %d})"


def _ip_hash(request) -> str:
    return hmac.new(settings.SECRET_KEY.encode(), client_ip(request).encode(), hashlib.sha256).hexdigest()


def _signed_in(request) -> User | None:
    """Who is signed in on a public route. Those have no auth step, so in Cognito mode the token is read here."""
    user = cognito.user_from_request(request) if settings.AUTH_MODE == "cognito" else request.user
    return user if user is not None and user.is_authenticated and user.is_active else None


def _limit_signups(request, user: User | None) -> None:
    """Someone signed in is counted by account, so people on the clubhouse Wi-Fi do not use up each other's requests."""
    if user is None:
        return _rate_limit(request, "signup")
    _rate_limit(request, "signup_user", hmac.new(settings.SECRET_KEY.encode(), f"user:{user.pk}".encode(), hashlib.sha256).hexdigest())
    _rate_limit(request, "signup_addr")


def _rate_limit(request, kind: str, who: str = "") -> None:
    """Raise 429 when this address (or `who`, a hash) has made too many writes of this kind in the last hour."""
    ip = who or _ip_hash(request)
    now = timezone.now()
    PublicAction.objects.filter(created_at__lt=now - timedelta(days=2)).delete()
    recent = PublicAction.objects.filter(kind=kind, ip_hash=ip, created_at__gte=now - timedelta(hours=1)).count()
    if recent >= LIMITS[kind]:
        log_event("crew_rate_limited", request, level=logging.WARNING, kind=kind)
        raise HttpError(429, "Too many requests from your address. Please try again in an hour.")
    PublicAction.objects.create(kind=kind, ip_hash=ip)


def _csrf(request):
    from api.api import _check_csrf      # imported late: api.api imports this module
    _check_csrf(request)


def _clean_email(value: str) -> str:
    value = value.strip()
    try:
        validate_email(value)
    except ValidationError:
        raise HttpError(422, "Enter a valid email address")
    return value


def _need(value: str, what: str) -> str:
    value = value.strip()
    if not value:
        raise HttpError(422, f"{what} is required")
    return value


def _fingerprint(*parts) -> str:
    """Changes when any part does, so a page can send back what it was showing."""
    return hashlib.sha256(json.dumps(parts, default=str).encode()).hexdigest()[:16]


def _conflict(code: str, detail: str) -> JsonResponse:
    """A 409 the page can recognise by its code. Returned, not raised: only before anything has been written."""
    return JsonResponse({"detail": detail, "code": code}, status=409)


def _contact_for(boat: Boat) -> dict:
    """What a sailor sees after being accepted: the skipper's chosen contact route."""
    info = BoatCrewInfo.objects.filter(boat=boat).first()
    if info is None:
        return {"note": "The skipper will contact you."}
    out = {"name": info.contact_name or boat.skipper}
    if info.contact_preference == "email" and info.contact_email:
        out["email"] = info.contact_email
    elif info.contact_preference == "phone" and info.contact_phone:
        out["phone"] = info.contact_phone
    else:
        out["note"] = "The skipper will contact you."
    return out


# ---- schemas ------------------------------------------------------------------------------------------------
class SignupIn(Schema):
    posting_id: int | None = None
    boat_id: int | None = None
    race_id: int | None = None
    event_id: int | None = None
    series_id: int | None = None                         # regular crew for one series of a boat
    posting_key: str = Field("", max_length=16)          # the opening as the sailor's page showed it ("key" on the board)
    acknowledged: bool = False                           # the sailor ticked the crew-board terms
    name: str = Field(max_length=80)
    email: str = Field(max_length=254)
    phone: str = Field("", max_length=30)
    experience: str = Field("", max_length=200)
    message: str = Field("", max_length=500)
    website: str = Field("", max_length=200)             # honeypot: real people never see or fill this


class TokenIn(Schema):
    token: str = Field(max_length=100)
    rev: str = Field("", max_length=16)        # from /signups/status: needed once the sign-up has changed boats


class SkipperRequestIn(Schema):
    name: str = Field(max_length=80)
    email: str = Field(max_length=254)
    boat_id: int | None = None
    boat_text: str = Field("", max_length=120)
    message: str = Field("", max_length=300)
    website: str = Field("", max_length=200)


class RegisterIn(Schema):
    username: str = Field(max_length=150)
    password: str = Field(max_length=256)
    name: str = Field(max_length=80)
    email: str = Field(max_length=254)
    website: str = Field("", max_length=200)


class InfoIn(Schema):
    notes: str = Field("", max_length=500)
    contact_name: str = Field("", max_length=80)
    contact_email: str = Field("", max_length=254)
    contact_phone: str = Field("", max_length=30)
    contact_preference: str = Field("app", pattern="^(app|email|phone)$")
    crew_size: int | None = Field(None, ge=1, le=30)      # people the boat takes racing, skipper included


class PostingIn(Schema):
    series_id: int | None = None          # new postings only: one opening for each upcoming race the boat is racing
    race_id: int | None = None
    event_id: int | None = None
    role: str = Field("", max_length=60)
    spots: int = Field(1, ge=0, le=20)    # 0 only when editing an automatic opening that is full
    experience: str = Field("", max_length=120)
    notes: str = Field("", max_length=500)
    is_open: bool = True
    rev: str = Field("", max_length=16)   # edits only: the opening as the skipper's page showed it ("rev" in the overview)


class AlertIn(Schema):
    name: str = Field("", max_length=80)
    email: str = Field(max_length=254)
    frequency: str = Field("weekly", pattern="^(daily|weekly)$")
    boat_ids: list[int] = Field([], max_length=40)          # boats to hear about straight away instead of in the digest
    website: str = Field("", max_length=200)


class AlertTokenIn(Schema):
    email: str = Field(max_length=254)
    token: str = Field(max_length=100)


class AlertPrefsSaveIn(AlertTokenIn):
    frequency: str = Field(pattern="^(daily|weekly)$")
    boat_ids: list[int] = Field(max_length=40)


class RaceStatusIn(Schema):
    boat_id: int | None = None                 # whose roster the page was showing
    status: str = Field(pattern="^(in|out)$")
    over: bool = False                         # the skipper was told the place has been filled and wants them anyway


class RespondIn(Schema):
    status: str = Field(pattern="^(pending|accepted|declined)$")
    boat_id: int | None = None                 # for a sailor open to any boat: which of the skipper's boats takes them
    rev: str = Field("", max_length=16)        # the request as the page showed it: it can move to another of their boats
    over: bool = False                         # the skipper was told there is no spot left and wants them anyway


class SkipperAccountIn(Schema):
    username: str = Field(max_length=150)
    password: str = Field(max_length=256)
    name: str = Field("", max_length=80)
    email: str = Field("", max_length=254)
    boat_ids: list[int] = Field(min_length=1, max_length=20)


class LinkIn(Schema):
    user_id: int
    boat_id: int


class ApproveIn(Schema):
    username: str = Field(max_length=150)
    password: str = Field(max_length=256)
    boat_ids: list[int] = Field(min_length=1, max_length=20)


# ---- public: browse -----------------------------------------------------------------------------------------
@public_router.get("/board")
def board(request):
    """Who needs crew. Counts and the skipper's own posting text only: no sailor's name or contact detail."""
    postings = (spots.live_openings()
                .annotate(interested=Count("signups", filter=Q(signups__status="pending"))))
    postings = list(postings)
    filled = spots.filled(postings)
    notes = {i.boat_id: i.notes for i in BoatCrewInfo.objects.all()}
    boats: dict[int, dict] = {}
    for p in postings:
        if filled[p.id] >= p.spots:                           # every spot is taken: nothing left to offer publicly
            continue
        b = boats.setdefault(p.boat_id, {
            "boat_id": p.boat_id, "name": p.boat.name, "sail_number": p.boat.sail_number, "design": p.boat.design,
            "fleet": p.boat.default_fleet.name if p.boat.default_fleet else "",
            "notes": notes.get(p.boat_id, ""), "postings": []})
        b["postings"].append({"id": p.id, "key": _opening_key(p), "race_id": p.race_id, "event_id": p.event_id, "race": _target_label(p),
                              "race_date": _target_date(p), "series_id": p.race.series_id if p.race_id else None, "role": p.role, "spots": p.spots - filled[p.id],
                              "experience": p.experience, "notes": p.notes, "interested": p.interested})
    volunteers = {r["race_id"]: r["n"] for r in CrewSignup.objects.filter(
        boat__isnull=True, status__in=["pending", "accepted"]).values("race_id").annotate(n=Count("id"))}
    unplaced = CrewSignup.objects.filter(boat__isnull=True, race__isnull=True, event__isnull=True, status="pending")
    anywhere = unplaced.filter(series__isnull=True).count()
    by_series = {r["series_id"]: r["n"] for r in unplaced.filter(series__isnull=False).values("series_id").annotate(n=Count("id"))}
    # sailors open to any race count for every race, along with the ones who offered for that race in particular
    races = [{"race_id": r.id, "label": _race_label(r), "date": r.date, "volunteers": volunteers.get(r.id, 0) + by_series.get(r.series_id, 0) + anywhere}
             for r in _upcoming_races().order_by("date")]
    return {"boats": sorted(boats.values(), key=lambda x: x["name"].lower()), "races": races,
            "open_to_any": anywhere}


def _crewable_boats():
    """Boats a sailor can ask to crew on: club members' boats, and any boat that already has a skipper login."""
    return Boat.objects.filter(active=True).filter(Q(is_member=True) | Q(managers__isnull=False)).distinct()


@public_router.get("/options")
def options(request):
    """Choices for the sign-up form."""
    registered = Boat.objects.filter(managers__isnull=False).distinct().order_by("name")
    return {"boats": list(registered.values("id", "name", "sail_number")),       # boats with a skipper login
            "all_boats": list(Boat.objects.order_by("name").values("id", "name", "sail_number")),
            "crew_boats": list(_crewable_boats().order_by("name").values("id", "name", "sail_number")),
            "races": [{"id": r.id, "label": _race_label(r)} for r in _upcoming_races().order_by("date")],
            "events": [{"id": e.id, "label": e.label()} for e in season.upcoming_events()],
            "alerts_enabled": alerts.enabled()}


# ---- public: sign up to crew --------------------------------------------------------------------------------
def _opening_key(p: CrewPosting) -> str:
    """What a sailor agrees to when they ask for this opening."""
    return _fingerprint(p.race_id, p.event_id, _target_date(p), p.role)


def _moved_since(p: CrewPosting, data: SignupIn) -> bool:
    """The opening is no longer the one on the sailor's page. Pages from before "key" still say which race they showed,
    and "any race" is said by sending null."""
    said_target = {"race_id", "event_id"} & data.model_fields_set
    return (bool(data.posting_key) and data.posting_key != _opening_key(p)
            or bool(said_target) and (data.race_id, data.event_id) != (p.race_id, p.event_id)
            or data.boat_id is not None and data.boat_id != p.boat_id)


def _signup_out(su: CrewSignup, off: dict[int, str] | None = None) -> dict:
    """`off` is season.called_off for a whole list, so that a long one is not looked up row by row."""
    out = {"id": su.id, "status": su.status, "created": su.created_at,
           "rev": _signup_rev(su), "called_off": (season.called_off([su]) if off is None else off)[su.id],
           "boat": su.boat.name if su.boat else "", "boat_id": su.boat_id,
           "race": _target_label(su), "race_id": su.race_id, "event_id": su.event_id,
           "role": su.posting.role if su.posting else "", "message": su.message}
    if su.status == CrewSignup.Status.ACCEPTED and su.boat:
        out["skipper_contact"] = _contact_for(su.boat)
    return out


def _signup_rev(su: CrewSignup) -> str:
    """Which boat and race a sign-up is for. The same sign-up can move to another boat (my_leave_boat, skipper_respond)."""
    return _fingerprint(su.boat_id, su.race_id, su.event_id, su.series_id)


def _signup_moved(su: CrewSignup, rev: str) -> bool:
    """The page was about another boat or race. One from before "rev" cannot say which it showed, so it may act only on a
    sign-up that has never left a boat."""
    return rev != _signup_rev(su) if rev else bool(su.left_boats)


LEFT_BOAT = ("signup_changed", "You have left the crew this question was about, so there is nothing to answer and nothing was changed.")
SIGNUP_MOVED = ("signup_changed", "This sign-up changed after you opened this page, so nothing was done. Reload the page, check how it is now, then try again.")


def _adopt_signups(user) -> None:
    """Sign-ups made before signing in (or on another device) belong to the account whose verified email they used."""
    email = (getattr(user, "email", "") or "").strip()
    if email:
        CrewSignup.objects.filter(user__isnull=True, email__iexact=email).update(user=user)


def _emailed_lately(boat: Boat) -> bool:
    """An email to this boat's contact went off in the last week. Counted from emails that were sent, not from requests:
    one that failed told nobody."""
    return bool(boat.contact_email) and CrewSignup.objects.filter(
        boat=boat, skipper_emailed_at__gte=timezone.now() - timedelta(days=7)).exists()


def _invite_unclaimed_boat(boat: Boat) -> bool:
    """A sailor asked to crew on a boat nobody has claimed here yet: tell the boat's contact (at most once a week, see
    _emailed_lately), so they sign in and the waiting requests show up. The sailor's details stay private until the
    skipper is linked. False when there is nobody to tell."""
    if not boat.contact_email:
        return False
    return alerts.send_mail(boat.contact_email, f"A sailor wants to crew on {boat.name}",
                     f"Someone has asked to join the crew of {boat.name} through the club's crew board.\n\n"
                     f"To see the request and answer it, sign in on the club website with this email address "
                     f"({settings.PUBLIC_URL.rsplit('/results', 1)[0]}/members/), then open the crew screen. "
                     f"If your sign-in does not link to {boat.name}, ask the race committee to link you to the boat.\n")


# The emails below carry no sailor's contact details or message: those stay behind the skipper's sign-in.
def _what(su: CrewSignup) -> str:
    return _target_label(su) or "the whole season"


def _tell_skipper_requested(su: CrewSignup) -> bool:
    to = season.skipper_email(su.boat)
    return bool(to) and alerts.send_mail(
        to, f"{su.boat.name}: someone wants to crew",
        f"A sailor has asked to crew on {su.boat.name} for {_what(su)}.\n\n"
        f"Sign in to see who it is and answer: {settings.PUBLIC_URL}/skipper\n")


def _tell_skippers_of_offer(su: CrewSignup) -> bool:
    """A sailor will crew on any boat: tell each skipper with a place left in an opening that fits. They are the ones
    who can see the offer. False when no skipper was reached."""
    what = _target_label(su) or "any race"
    sent: dict[str, bool] = {}
    for boat in {p.boat_id: p.boat for p in spots.openings_for(su)}.values():
        to = season.skipper_email(boat).strip().lower()
        if not to or to in sent or to == spots.person(su) or not boat.managers.exists():
            continue
        sent[to] = alerts.send_mail(to, f"{boat.name}: a sailor is offering to crew",
                                    f"A sailor has offered to crew on any boat for {what}, and {boat.name} has an opening.\n\n"
                                    f"Sign in to see who it is and answer: {settings.PUBLIC_URL}/skipper\n")
    return any(sent.values())


def _nobody_told(su: CrewSignup) -> dict:
    """No skipper could be emailed. Remember to tell the sailor when an opening turns up (season.tell_waiting_sailors),
    and tell the race committee now. Returns what actually happened, for the page to say."""
    if not alerts.enabled():
        return {"committee_told": False, "will_email": False}
    # with an opening already there, its skipper sees the request at their next sign-in: there is no other one to wait for
    su.wants_opening = su.posting_id is None and not spots.openings_for(su)
    su.save(update_fields=["wants_opening"])
    committee = bool(settings.CREW_COMMITTEE_EMAIL) and alerts.send_mail(
        settings.CREW_COMMITTEE_EMAIL, "Crew board: a sailor needs a boat",
        f"A sailor has offered to crew on {su.boat.name if su.boat else 'any boat'} for {_target_label(su) or 'any race'}, "
        f"but there is no skipper the crew board can email about it.\n\n"
        f"Sign in to see who it is, under Crew board, Sign-ups: {settings.PUBLIC_URL}/\n")
    return {"committee_told": committee, "will_email": su.wants_opening}


def _tell_skipper_withdrew(su: CrewSignup) -> None:
    to = season.skipper_email(su.boat)
    if to:
        alerts.send_mail(to, f"{su.boat.name}: {su.name} has withdrawn",
                         f"{su.name} is no longer crewing on {su.boat.name} for {_what(su)}.\n\n"
                         f"See the roster: {settings.PUBLIC_URL}/skipper\n")


def _tell_sailor_answer(su: CrewSignup, boat: Boat) -> None:
    if su.status == "accepted":
        contact = _contact_for(boat)
        reach = "\n".join(contact[k] for k in ("name", "email", "phone", "note") if contact.get(k))
        subject = f"You're on the crew of {boat.name}"
        body = (f"Hello {su.name},\n\n{boat.name} has accepted you as crew for {_what(su)}.\n\nYour skipper:\n{reach}\n\n"
                f"To see or change your sign-ups, sign in with this email address: {settings.PUBLIC_URL}/crew/my\n")
    else:
        subject = f"{boat.name} cannot take you this time"
        body = (f"Hello {su.name},\n\n{boat.name} cannot take you as crew for {_what(su)}.\n\n"
                f"Other boats may need crew: {settings.PUBLIC_URL}/crew\n")
    alerts.send_mail(su.email, subject, body)


def _withdraw(su: CrewSignup) -> None:
    t = season.target_from_key(season.target_of(su).key) if su.status == "accepted" and su.boat and season.target_of(su) else None
    if su.status == "accepted" and su.boat:
        season.hold(su.boat)
    regular = season.regular_places(su, t) if t and not season.pulled_out(su.boat, t) else []
    said = spots.answers(regular).get((regular[0].pk, *t.ids)) if regular else None
    if regular and (said is None or said.status != "out"):
        # also on the regular crew, which would keep them aboard: they are out of this race, and answer() closes this request
        season.answer(regular[0], t, "out", "crew")
        su.refresh_from_db()
        return
    was_accepted, su.wants_opening = su.status == "accepted", False
    su.status = CrewSignup.Status.WITHDRAWN
    su.save(update_fields=["status", "wants_opening"])
    if su.boat:
        season.sync_openings(su.boat)
        if was_accepted:
            _tell_skipper_withdrew(su)


@public_router.post("/signups")
def create_signup(request, data: SignupIn):
    _csrf(request)
    if data.website.strip():                              # a bot filled the hidden field: pretend it worked
        return {"id": 0, "token": "", "status": "pending"}
    name, email = _need(data.name, "Your name"), _clean_email(data.email)
    if not data.acknowledged:
        raise HttpError(422, "Please tick the box to confirm you understand how the crew board works")
    user = _signed_in(request)
    token = CrewSignup.new_token()
    # Checked and saved in one go, so two people cannot both be last and the opening cannot move in between.
    with transaction.atomic():
        posting = None
        if data.posting_id is not None:
            posting = CrewPosting.objects.filter(pk=data.posting_id, is_open=True, boat__active=True).select_related(
                "boat", "race", "race__series", "event").first()
            if posting is None:
                raise HttpError(404, "That opening has closed. Pick another one, or offer to crew on any boat.")
            if _moved_since(posting, data):
                return _conflict("opening_changed", f"{posting.boat.name} has changed this opening. It is now {posting.role or 'Crew'} for "
                                 f"{_target_label(posting) or 'any race this season'}. Your request was not sent.")
            boat, race, event = posting.boat, posting.race, posting.event
            if (race and not _upcoming_races().filter(pk=race.pk).exists()) or (event and event.date < date.today()):
                raise HttpError(409, "That race has already been sailed or is no longer scheduled")
        else:
            boat = get_object_or_404(_crewable_boats(), pk=data.boat_id) if data.boat_id else None
            race = get_object_or_404(_upcoming_races(), pk=data.race_id) if data.race_id else None
            event = get_object_or_404(season.upcoming_events(), pk=data.event_id) if data.event_id and not race else None
        series = None
        if data.series_id and posting is None and not race and not event:
            if boat is None:
                raise HttpError(422, "Choose a boat to join a series")
            series = get_object_or_404(Series.objects.exclude(status=Series.Status.DRAFT), pk=data.series_id)
        off = season.called_off([CrewSignup(boat=boat, race=race, event=event, series=series)])[None] if boat else ""
        if off:
            raise HttpError(409, f"{boat.name} is not sailing that. Pick another boat, or offer to crew on any boat." if off == "boat"
                            else "That series has no races left to sail. Pick another one.")
        # one request per person for a boat and race, whether or not they picked an opening
        dup = CrewSignup.objects.filter(email__iexact=email, boat=boat, race=race, event=event, series=series) \
            .exclude(status__in=["withdrawn", "declined"]).exists()
        if not dup:
            if posting and spots.filled([posting])[posting.id] >= posting.spots:
                return _conflict("opening_full", "That opening has just been filled. Pick another one, or offer to crew on any boat.")
            if boat and CrewSignup.objects.filter(boat=boat, status="pending").count() >= MAX_PENDING_PER_BOAT:
                raise HttpError(409, "This boat has plenty of requests waiting. Try another boat or a race.")
            _limit_signups(request, user)
            su = CrewSignup.objects.create(
                posting=posting, boat=boat, race=race, event=event, series=series, user=user, acknowledged_at=timezone.now(), name=name, email=email, phone=data.phone.strip(),
                experience=data.experience.strip(), message=data.message.strip(), token_hash=hash_token(token))
    if dup:
        if user:
            _adopt_signups(user)
            raise HttpError(409, "You have already signed up for this. You can see it under \"Your requests\".")
        raise HttpError(409, "You have already signed up for this")
    earlier = False
    if boat and boat.managers.exists():
        sent = _tell_skipper_requested(su)
    elif boat:
        earlier = _emailed_lately(boat)
        sent = not earlier and _invite_unclaimed_boat(boat)
    else:
        sent = _tell_skippers_of_offer(su)
    if sent:
        su.skipper_emailed_at = timezone.now()
        su.save(update_fields=["skipper_emailed_at"])
    outcome = {"skipper_told": sent or earlier, "told_earlier": earlier,
               **({"committee_told": False, "will_email": False} if sent or earlier else _nobody_told(su))}
    log_event("crew_signup", request, boat=boat.id if boat else "-", race=race.id if race else "-",
              outside=event.id if event else "-")
    return {"id": su.id, "token": token, "status": su.status, "boat": boat.name if boat else "", "race": _target_label(su),
            "role": posting.role if posting else "", **outcome}


def _by_token(token: str) -> CrewSignup:
    token = token.strip()
    su = CrewSignup.objects.filter(token_hash=hash_token(token)).select_related(
        "boat", "race", "race__series", "event", "posting").first() if token else None
    if su is None:
        raise HttpError(404, "Sign-up not found")
    return su


@public_router.post("/signups/status")
def signup_status(request, data: TokenIn):
    _csrf(request)
    return _signup_out(_by_token(data.token))


@public_router.post("/signups/withdraw")
def signup_withdraw(request, data: TokenIn):
    _csrf(request)
    su = _by_token(data.token)
    if _signup_moved(su, data.rev):
        return _conflict(*SIGNUP_MOVED)
    _withdraw(su)
    return _signup_out(su)


@public_router.post("/skipper-requests")
def skipper_request(request, data: SkipperRequestIn):
    require_password_mode()
    _csrf(request)
    if data.website.strip():
        return {"ok": True}
    name, email = _need(data.name, "Your name"), _clean_email(data.email)
    boat = Boat.objects.filter(pk=data.boat_id).first() if data.boat_id else None
    if boat is None and not data.boat_text.strip():
        raise HttpError(422, "Tell us which boat you skipper")
    if SkipperRequest.objects.filter(email__iexact=email, status="pending").exists():
        raise HttpError(409, "You already have a request waiting for the race committee")
    _rate_limit(request, "skipper_req")
    SkipperRequest.objects.create(name=name, email=email, boat=boat, boat_text=data.boat_text.strip(),
                                  message=data.message.strip())
    log_event("skipper_request", request)
    return {"ok": True}


@public_router.post("/register")
def register_crew(request, data: RegisterIn):
    """Optional crew account: lets a sailor see and withdraw their sign-ups without keeping a link."""
    require_password_mode()
    _csrf(request)
    if data.website.strip():
        return {"ok": True}
    username, name, email = _need(data.username, "Username"), _need(data.name, "Your name"), _clean_email(data.email)
    if User.objects.filter(username__iexact=username).exists():
        raise HttpError(409, "That username is taken")
    try:
        validate_password(data.password, User(username=username, first_name=name[:150], email=email))
    except ValidationError as e:
        raise HttpError(422, " ".join(e.messages))
    _rate_limit(request, "register")
    with transaction.atomic():
        user = User.objects.create_user(username=username, email=email, first_name=name[:150],
                                        password=data.password, is_staff=False, is_superuser=False)
        AccountProfile.objects.update_or_create(user=user, defaults={"role": "crew", "must_change_password": False})
    log_event("crew_registered", request, username)
    user = authenticate(request=request, username=username, password=data.password)
    if user is not None:
        login(request, user)
    return {"ok": True}


# ---- public: crew alerts by email ---------------------------------------------------------------------------
@public_router.post("/alerts")
def alert_subscribe(request, data: AlertIn):
    """Ask for an email when a boat needs crew. Nothing is sent until the address confirms through a link."""
    _csrf(request)
    if not alerts.enabled():
        raise HttpError(503, "Crew alerts are not switched on yet")
    if data.website.strip():
        return {"ok": True}
    email = _clean_email(data.email).lower()
    _rate_limit(request, "alert")
    alert, created = CrewAlert.objects.get_or_create(email=email, defaults={"name": data.name.strip()[:80]})
    if alert.confirmed and alert.active:
        # Already on the list: change nothing (anyone could type this address) and mail a settings link to the owner.
        alerts.send_manage_link(alert)
        return {"ok": True}
    if data.name.strip() and not alert.confirmed:
        alert.name = data.name.strip()[:80]
    alert.active, alert.confirmed, alert.frequency = True, False, data.frequency      # the mailbox has to say yes each time
    alert.save(update_fields=["name", "active", "confirmed", "frequency"])
    _set_followed(alert, data.boat_ids)
    alerts.send_confirmation(alert)
    log_event("crew_alert_requested", request)
    return {"ok": True}


def _set_followed(alert: CrewAlert, boat_ids: list[int]) -> None:
    ids = set(Boat.objects.filter(pk__in=boat_ids).values_list("pk", flat=True))
    alert.boats.exclude(boat_id__in=ids).delete()
    for bid in ids - set(alert.boats.values_list("boat_id", flat=True)):
        CrewAlertBoat.objects.create(alert=alert, boat_id=bid)


def _alert_for(data: AlertTokenIn, purpose: str) -> CrewAlert:
    email = data.email.strip().lower()
    alert = CrewAlert.objects.filter(email=email).first()
    if alert is None or not alerts.token_ok(purpose, email, data.token):
        raise HttpError(404, "This link is not valid")
    return alert


@public_router.post("/alerts/confirm")
def alert_confirm(request, data: AlertTokenIn):
    _csrf(request)
    alert = _alert_for(data, "confirm")
    alert.confirmed, alert.active = True, True
    alert.last_digest_at = alert.last_digest_at or timezone.now()       # the first digest comes a full period from now
    alert.save(update_fields=["confirmed", "active", "last_digest_at"])
    log_event("crew_alert_confirmed", request)
    return {"ok": True}


@public_router.post("/alerts/prefs")
def alert_prefs(request, data: AlertTokenIn):
    """The settings page behind the 'change how often or which boats' link in every alert email."""
    _csrf(request)
    alert = _alert_for(data, "manage")
    return {"name": alert.name, "frequency": alert.frequency, "active": alert.active and alert.confirmed,
            "boat_ids": list(alert.boats.values_list("boat_id", flat=True)),
            "boats": list(Boat.objects.filter(managers__isnull=False).distinct().order_by("name").values("id", "name"))}


@public_router.post("/alerts/prefs/save")
def alert_prefs_save(request, data: AlertPrefsSaveIn):
    _csrf(request)
    alert = _alert_for(data, "manage")
    alert.frequency, alert.confirmed, alert.active = data.frequency, True, True     # the link went to this mailbox
    alert.last_digest_at = alert.last_digest_at or timezone.now()
    alert.save(update_fields=["frequency", "confirmed", "active", "last_digest_at"])
    _set_followed(alert, data.boat_ids)
    log_event("crew_alert_prefs", request)
    return {"ok": True}


@public_router.post("/alerts/unsubscribe")
def alert_unsubscribe(request, data: AlertTokenIn):
    _csrf(request)
    alert = _alert_for(data, "unsubscribe")
    alert.active = False
    alert.save(update_fields=["active"])
    log_event("crew_alert_stopped", request)
    return {"ok": True}


# ---- public: a regular crew member answers "can you sail this one?" --------------------------------------------
class RsvpIn(Schema):
    signup_id: int
    target: str = Field(max_length=30)
    token: str = Field(max_length=100)


class RsvpAnswerIn(RsvpIn):
    status: str = Field(pattern="^(in|out)$")


def _rsvp(data: RsvpIn):
    """(sign-up, race or event, None), or a conflict in the last place when the link is for a boat they have left."""
    su = CrewSignup.objects.filter(pk=data.signup_id).select_related("boat").first()
    t = season.target_from_key(data.target)
    link = season.rsvp_check(su, data.target, data.token) if su and t else ""
    if not link:
        raise HttpError(404, "This link is not valid, or the race has passed")
    if link == "left":
        return su, t, _conflict(*LEFT_BOAT)
    if su.status != "accepted" and su.boat:                     # asked about a request that has ended, but on the crew another way
        su = next(iter(season.regular_places(su, t)), su)
    if not season.covers(su, t):
        raise HttpError(404, "This link is not valid, or the race has passed")
    return su, t, None


@public_router.post("/rsvp")
def rsvp_info(request, data: RsvpIn):
    _csrf(request)
    su, t, left = _rsvp(data)
    if left:
        return left
    status, separate = season.standing(su, t)
    return {"name": su.name, "boat": su.boat.name, "label": t.label, "date": t.date,
            "status": status if season.is_sailing(su.boat, t) else "cancelled", "separate": separate}


def _must_be_sailing(su: CrewSignup, t: season.Target) -> None:
    if not season.is_sailing(su.boat, t):
        raise HttpError(409, f"{su.boat.name} is not sailing that one, so there is nothing to answer")


def _place_filled(su: CrewSignup, t: season.Target):
    return _conflict("boat_full", f"{su.boat.name} has filled your place for {t.label}, so you are still marked out. The skipper can "
                     "see that you would like to sail, and can still decide to take you.")


@public_router.post("/rsvp/answer")
def rsvp_answer(request, data: RsvpAnswerIn):
    _csrf(request)
    su, t, left = _rsvp(data)
    if left:
        return left
    _must_be_sailing(su, t)
    try:
        if not season.answer(su, t, data.status, "crew"):       # they left between the check and the saving
            return _conflict(*LEFT_BOAT)
    except season.PlaceFilled:
        return _place_filled(su, t)
    log_event("crew_rsvp", request, boat=su.boat_id, target=t.key, status=data.status)
    return {"ok": True, "status": data.status}


# ---- crew account ---------------------------------------------------------------------------------------------
@crew_router.get("/my/signups")
def my_signups(request):
    _adopt_signups(request.user)
    rows = list(CrewSignup.objects.filter(user=request.user).select_related("boat", "race", "race__series", "event", "series", "posting"))
    off = season.called_off(rows)
    outs = {pk for pk, _, _ in spots.outs_of([x for x in rows if x.status == "accepted" and (x.race_id or x.event_id)])}
    return [{**_signup_out(x, off), "marked_out": x.id in outs} for x in rows]


@crew_router.get("/my/boat-claims")
def my_boat_claims(request):
    """The boats this person has asked to manage and is still waiting on the race committee for."""
    qs = BoatClaim.objects.filter(user=request.user, status="pending").select_related("boat")
    return [{"id": c.id, "boat_id": c.boat_id, "boat": c.boat.name, "sail_number": c.boat.sail_number} for c in qs]


@crew_router.post("/my/signups/{pk}/withdraw")
def my_withdraw(request, pk: int, rev: str = ""):
    _adopt_signups(request.user)
    su = get_object_or_404(CrewSignup, pk=pk, user=request.user)
    if _signup_moved(su, rev):
        return _conflict(*SIGNUP_MOVED)
    _withdraw(su)
    return {"ok": True}


@crew_router.post("/my/signups/{pk}/leave")
def my_leave_boat(request, pk: int, rev: str = ""):
    """A regular crew member steps off the boat. Their request goes back to "available for any boat" (in the same
    series, if they joined for one), so other skippers can pick them up, and the skipper is told. This boat cannot take
    that offer, or another they had open: only a new request puts them back. Any other regular place they had on it ends
    too, and so does any request for one that it has not accepted. A race they were accepted for by itself is a promise of its own: it stays, and the skipper is reminded of it."""
    _adopt_signups(request.user)
    su = get_object_or_404(CrewSignup.objects.select_related("boat"), pk=pk, user=request.user, status="accepted",
                           race=None, event=None, boat__isnull=False)
    boat = su.boat
    if _signup_moved(su, rev):
        return _conflict(*SIGNUP_MOVED)
    with transaction.atomic():
        season.hold(boat)
        CrewRaceStatus.objects.filter(signup=su).delete()
        here = CrewSignup.objects.filter(boat=boat, status="accepted", email__iexact=su.email.strip()).exclude(pk=su.pk)
        here.filter(race=None, event=None).update(status=CrewSignup.Status.WITHDRAWN)
        # waiting or declined: the skipper could still accept either, and put them back on a boat they chose to leave
        CrewSignup.objects.filter(boat=boat, status__in=["pending", "declined"], email__iexact=su.email.strip(), race=None, event=None) \
            .update(status=CrewSignup.Status.WITHDRAWN, wants_opening=False)
        still = [_target_label(x) for x in here.filter(spots.still_coming()).exclude(race=None, event=None).select_related("race__series", "event")]
        su.boat, su.posting, su.status, su.accepted_at, su.seen_by_skipper = None, None, "pending", None, False
        su.save(update_fields=["boat", "posting", "status", "accepted_at", "seen_by_skipper"])
        for offer in CrewSignup.objects.filter(boat=None, status="pending", email__iexact=su.email.strip()):
            offer.left_boats = sorted({*offer.left_boats, boat.id})
            offer.save(update_fields=["left_boats"])
        su.refresh_from_db(fields=["left_boats"])
        season.sync_openings(boat)
    to = season.skipper_email(boat)
    if to:
        alerts.send_mail(to, f"{boat.name}: {su.name} has left the crew",
                         f"{su.name} has left {boat.name}'s crew and is available for other boats.\n\n"
                         + (f"You had also accepted them for these by themselves, and they are still down to sail them: {', '.join(still)}.\n\n" if still else "") +
                         f"See the roster: {settings.PUBLIC_URL}/skipper\n")
    if not _tell_skippers_of_offer(su):
        _nobody_told(su)
    log_event("crew_left_boat", request, boat=boat.id)
    return {"ok": True}


class MyRaceAnswerIn(Schema):
    status: str = Field(pattern="^(in|out)$")


def _my_season_signup(user, pk: int) -> CrewSignup:
    _adopt_signups(user)
    su = get_object_or_404(CrewSignup.objects.select_related("boat"), pk=pk, user=user, status="accepted",
                           race=None, event=None, boat__isnull=False)
    return su


@crew_router.get("/my/signups/{pk}/races")
def my_season_races(request, pk: int):
    """The coming races of the boat a season crew member is on, with their in/out for each, or "cancelled" where the boat
    has pulled out."""
    su = _my_season_signup(request.user, pk)
    places = season.places_of(su)
    answers = spots.answers(places)
    rows = [(t, season.attendance(places, answers, t)) for t in season.targets_for(su.boat)] + [(t, ("cancelled", False)) for t in season.pulled_out_targets(su.boat)]
    return [{"key": t.key, "label": t.label, "date": t.date, "status": here[0], "separate": here[1]}
            for t, here in sorted(rows, key=lambda x: (x[0].date, x[0].kind, x[0].obj.pk)) if season.covers(su, t)]


@crew_router.post("/my/signups/{pk}/races/{key}")
def my_season_answer(request, pk: int, key: str, data: MyRaceAnswerIn, rev: str = ""):
    """A season crew member says they can or cannot sail one race; a "no" opens the spot for others. `rev` says which boat
    the page was showing. A page that does not say may answer only for a sign-up that has never changed boats."""
    su = _my_season_signup(request.user, pk)
    if _signup_moved(su, rev):
        return _conflict(*SIGNUP_MOVED)
    t = season.target_from_key(key)
    if t is None or not season.covers(su, t):
        raise HttpError(404, "That race is not coming up")
    _must_be_sailing(su, t)
    try:
        if not season.answer(su, t, data.status, "crew"):
            return _conflict(*SIGNUP_MOVED)
    except season.PlaceFilled:
        return _place_filled(su, t)
    log_event("crew_rsvp", request, boat=su.boat_id, target=t.key, status=data.status)
    return {"ok": True, "status": data.status}


# ---- skipper -------------------------------------------------------------------------------------------------
def _my_boats(user):
    return Boat.objects.filter(managers__user=user).select_related("default_fleet").distinct()


def _my_boat(user, boat_id: int) -> Boat:
    return get_object_or_404(_my_boats(user), pk=boat_id)


def _info_out(boat: Boat) -> dict:
    i = BoatCrewInfo.objects.filter(boat=boat).first()
    return {"notes": i.notes if i else "", "contact_name": i.contact_name if i else "",
            "contact_email": i.contact_email if i else "", "contact_phone": i.contact_phone if i else "",
            "contact_preference": i.contact_preference if i else "app",
            "crew_size": i.crew_size if i else None}


def _taking_crew(p: CrewPosting) -> bool:
    """Open as far as anyone can tell: an opening for a race the boat has pulled out of is not on the board."""
    return p.is_open and not season.pulled_out(p.boat, season.target_of(p))


def _posting_rev(p: CrewPosting) -> str:
    return _fingerprint(p.race_id, p.event_id, _target_date(p), p.role, p.spots, p.experience, p.notes, _taking_crew(p),
                        season.pulled_out(p.boat, season.target_of(p)))


def _posting_out(p: CrewPosting, filled: int | None = None) -> dict:
    filled = spots.filled([p])[p.id] if filled is None else filled
    return {"filled": filled, "id": p.id, "race_id": p.race_id, "event_id": p.event_id, "race": _target_label(p),
            "role": p.role, "spots": p.spots, "experience": p.experience, "notes": p.notes, "is_open": _taking_crew(p),
            "pulled_out": season.pulled_out(p.boat, season.target_of(p)), "rev": _posting_rev(p)}


def unseen_requests(user) -> int:
    return CrewSignup.objects.filter(spots.live_signups(), boat__managers__user=user, status="pending",
                                     seen_by_skipper=False).count()


@skipper_router.get("/skipper/overview")
def skipper_overview(request):
    boats = []
    for b in _my_boats(request.user):
        boats.append({"id": b.id, "name": b.name, "sail_number": b.sail_number, "design": b.design,
                      "info": _info_out(b), "unsent": len({who for who, _, _ in season.unsent_notices(b)}),
                      "postings": [_posting_out(p) for p in b.crew_postings.filter(removed=False).select_related("race", "race__series", "event")]})
    return {"boats": boats, "unseen": unseen_requests(request.user),
            "races": [{"id": r.id, "label": _race_label(r)} for r in _upcoming_races().order_by("date")],
            "events": [{"id": e.id, "label": e.label()} for e in season.upcoming_events()]}


@skipper_router.put("/skipper/boats/{boat_id}/info")
def skipper_info(request, boat_id: int, data: InfoIn):
    boat = _my_boat(request.user, boat_id)
    if data.contact_email.strip():
        _clean_email(data.contact_email)
    if data.contact_preference == "email" and not data.contact_email.strip():
        raise HttpError(422, "Add an email address, or choose another contact option")
    if data.contact_preference == "phone" and not data.contact_phone.strip():
        raise HttpError(422, "Add a phone number, or choose another contact option")
    BoatCrewInfo.objects.update_or_create(boat=boat, defaults={
        "notes": data.notes.strip(), "contact_name": data.contact_name.strip(),
        "contact_email": data.contact_email.strip(), "contact_phone": data.contact_phone.strip(),
        "contact_preference": data.contact_preference, "crew_size": data.crew_size})
    season.sync_openings(boat)
    return _info_out(boat)


def _apply_posting(p: CrewPosting, data: PostingIn) -> CrewPosting:
    p.race = get_object_or_404(_upcoming_races(), pk=data.race_id) if data.race_id else None
    p.event = get_object_or_404(season.upcoming_events(), pk=data.event_id) if data.event_id and not data.race_id else None
    p.role, p.spots, p.is_open = data.role.strip(), data.spots, data.is_open
    p.experience, p.notes = data.experience.strip(), data.notes.strip()
    p.save()
    return p


def _sail_after_all(p: CrewPosting) -> season.Target | None:
    """Recruiting again for something the boat had pulled out of means it is sailing it after all. Returns it if so, for
    _tell_crew_back once the change is saved."""
    t = season.target_of(p)
    return t if p.is_open and season.sail_after_all(p.boat, t) else None


def _tell_crew_back(boat: Boat, t: season.Target | None) -> None:
    if t is not None:
        season.notify_crew_racing(boat, [t], True)


def _just_posted(boat: Boat, data: PostingIn) -> CrewPosting | None:
    """The same opening sent twice (a double tap, or a retry on a bad connection) is one opening."""
    return CrewPosting.objects.filter(
        boat=boat, auto=False, removed=False, race_id=data.race_id, event_id=None if data.race_id else data.event_id,
        role=data.role.strip(), spots=data.spots, experience=data.experience.strip(), notes=data.notes.strip(),
        is_open=data.is_open, created_at__gte=timezone.now() - timedelta(seconds=REPEAT_SECONDS)).first()


@skipper_router.post("/skipper/boats/{boat_id}/postings")
def skipper_add_posting(request, boat_id: int, data: PostingIn):
    boat = _my_boat(request.user, boat_id)
    if boat.crew_postings.filter(removed=False).count() >= 80:
        raise HttpError(409, "That is a lot of postings. Close some first.")
    if data.spots < 1:
        raise HttpError(422, "An opening needs at least one spot")
    if data.series_id:
        series = get_object_or_404(Series.objects.exclude(status=Series.Status.DRAFT), pk=data.series_id)
        races = list(season.upcoming_races().filter(series=series).order_by("date", "number"))
        racing = season.racing_map(boat, races)
        races = [r for r in races if racing[r.id]["racing"]]
        if not races:
            raise HttpError(422, "The boat has no upcoming races in that series")
        wanted = [data.model_copy(update={"series_id": None, "race_id": r.id, "event_id": None}) for r in races]
        with transaction.atomic():
            there = [_just_posted(boat, w) for w in wanted]
            made = [_apply_posting(CrewPosting(boat=boat), w) for w, p in zip(wanted, there) if p is None]
            season.sync_openings(boat)
        alerts.notify_postings_later(made)
        return {**_posting_out((made or there)[0]), "created": len(made)}
    with transaction.atomic():
        posting = _just_posted(boat, data)
        if posting is not None:
            return _posting_out(posting)
        posting = _apply_posting(CrewPosting(boat=boat), data)
        back = _sail_after_all(posting)
        season.sync_openings(boat)
    _tell_crew_back(boat, back)
    alerts.notify_posting_later(posting)
    return _posting_out(posting)


def _my_posting(user, pk: int) -> CrewPosting:
    return get_object_or_404(CrewPosting.objects.filter(boat__managers__user=user, removed=False).distinct(), pk=pk)


def _out_of_date(posting: CrewPosting, data: PostingIn) -> bool:
    """The page this edit came from no longer shows the opening as it is, so saving it would undo someone's change. A page
    from before "rev" cannot tell us, so it may not bring the boat back to something it has pulled out of."""
    if data.rev:
        return data.rev != _posting_rev(posting)
    return data.is_open and season.pulled_out(posting.boat, season.target_of(CrewPosting(
        race=Race.objects.filter(pk=data.race_id).first(), event=None if data.race_id else OutsideEvent.objects.filter(pk=data.event_id).first())))


def _check_can_move(posting: CrewPosting) -> None:
    """Point an opening at another race only while nobody is counting on it. Requests still waiting keep their race."""
    if posting.auto:
        raise HttpError(409, "This opening comes from your crew size, so it stays with its race. Close it, and add an opening for the other race.")
    if posting.signups.filter(status="accepted").exists():
        raise HttpError(409, "You have accepted crew on this opening, so it stays with its race. Close it, and add an opening for the other race.")
    posting.signups.update(posting=None)


@skipper_router.put("/skipper/postings/{pk}")
def skipper_edit_posting(request, pk: int, data: PostingIn):
    with transaction.atomic():
        posting = _my_posting(request.user, pk)
        if _out_of_date(posting, data):
            return _conflict("posting_changed", "This opening changed after you opened this page, so nothing was saved. "
                             "Check how it is now, then try again.")
        was = (posting.race_id, posting.event_id, _taking_crew(posting))
        season.hold(posting.boat, closing=season.target_of(posting) if was[2] and not data.is_open else None)
        if (data.race_id or None, None if data.race_id else data.event_id or None) != was[:2]:
            _check_can_move(posting)
        if data.spots < 1 and not (spots.follows_roster(posting) and posting.spots == 0):
            raise HttpError(422, "An opening needs at least one spot")
        if posting.auto:                                  # from here on the hourly job keeps what the skipper chose
            posting.own_spots = posting.own_spots or data.spots != posting.spots
            posting.own_notes = posting.own_notes or data.notes.strip() != posting.notes
        if data.is_open != was[2]:
            posting.closed_by_skipper = not data.is_open
        posting = _apply_posting(posting, data)
        back = _sail_after_all(posting)
        season.sync_openings(posting.boat)
        posting.refresh_from_db()
    _tell_crew_back(posting.boat, back)
    if (posting.race_id, posting.event_id, posting.is_open) != was:        # a new race or a reopened posting; plain wording edits stay quiet
        alerts.notify_posting_later(posting)
    return _posting_out(posting)


def _delete_posting(find, rev: str):
    """Delete the opening `find` returns, but only as the page showed it ("rev"): the id alone could by now be another
    race's opening, with sailors waiting on it. Checked and deleted in one go."""
    with transaction.atomic():
        posting = find()
        if rev != _posting_rev(posting):
            return _conflict("posting_changed", "This opening changed after you opened this page, so nothing was deleted. "
                             "Check how it is now, then try again.")
        waiting = season.remove_opening(posting)
    season.tell_opening_gone(waiting)
    return {"ok": True}


@skipper_router.delete("/skipper/postings/{pk}")
def skipper_delete_posting(request, pk: int, rev: str = ""):
    return _delete_posting(lambda: _my_posting(request.user, pk), rev)


def _signup_full(su: CrewSignup, off: dict[int, str]) -> dict:
    """Everything the skipper may see about a sailor, contact included."""
    return {**_signup_out(su, off), "name": su.name, "email": su.email, "phone": su.phone,
            "experience": su.experience, "seen": su.seen_by_skipper}


def _offers(user) -> dict[int, dict[int, Boat]]:
    """Offers to crew on any boat that this skipper can see and accept, by id, each with their boats that can take it:
    those with a current opening it fits (spots.matches), never one the sailor left. Listing and accepting both use this."""
    live = list(spots.live_openings().filter(boat__in=_my_boats(user)))
    offers = CrewSignup.objects.filter(spots.live_signups(), boat__isnull=True).exclude(status="withdrawn") if live else []
    fits = {su.id: {p.boat_id: p.boat for p in live if spots.matches(su, p)} for su in offers}
    return {pk: boats for pk, boats in fits.items() if boats}


@skipper_router.get("/skipper/signups")
def skipper_signups(request):
    offers = _offers(request.user)
    rows = list(CrewSignup.objects.filter(spots.live_signups()).filter(Q(boat__in=_my_boats(request.user)) | Q(pk__in=list(offers)))
                .exclude(status="withdrawn").select_related("boat", "race", "race__series", "event", "series", "posting").distinct())
    off = season.called_off(rows)
    return [{**_signup_full(x, off), "boat_ids": sorted(offers.get(x.id, {}))} for x in rows]


@skipper_router.post("/skipper/signups/{pk}/respond")
def skipper_respond(request, pk: int, data: RespondIn):
    with transaction.atomic():                              # two accepts at once: the second sees the first
        su = CrewSignup.objects.filter(boat__managers__user=request.user, pk=pk).distinct().first()
        named = su is None and data.boat_id and not data.rev    # pages have always named the boat for an offer to any boat, and only then
        if not named and _signup_moved(su or get_object_or_404(CrewSignup, pk=pk), data.rev) and (su or _offers(request.user).get(pk)):
            return _conflict(*SIGNUP_MOVED)
        if su is None:
            # A sailor open to any boat has no boat yet: accepting one puts them on this skipper's boat.
            fits = _offers(request.user).get(pk, {})
            su = get_object_or_404(CrewSignup, pk=pk if fits else None, boat__isnull=True)
            if data.status == "declined":
                raise HttpError(422, "This sailor offered to crew on any boat; ignore the request, or accept it for your boat")
            if data.status == "accepted":
                boat = fits.get(data.boat_id) if data.boat_id else (next(iter(fits.values())) if len(fits) == 1 else None)
                if boat is None:
                    raise HttpError(422, "Choose which boat takes them. It needs an opening for what they offered.")
                su.boat = boat
        if su.status == "withdrawn":                        # they left while the skipper's page was open
            raise HttpError(409, "This sailor has withdrawn their request")
        if not CrewSignup.objects.filter(spots.live_signups(), pk=su.pk).exists():
            raise HttpError(409, "That series has no races left to sail" if su.series_id else "That race has already been sailed or is no longer scheduled")
        changed = data.status != su.status
        if data.status == "accepted" and changed:
            if season.called_off([su])[su.pk]:
                raise HttpError(409, f"{su.boat.name} is not sailing {_what(su)}. To take crew for it, first say you are sailing it.")
            if CrewSignup.objects.filter(boat=su.boat, race=su.race, event=su.event, series=su.series, status="accepted",
                                         email__iexact=su.email.strip()).exclude(pk=su.pk).exists():
                raise HttpError(409, "This sailor is already on your crew for that")
            full = [] if data.over else season.full_for(su, su.boat)
            if full:
                more = f" and {len(full) - 3} more" if len(full) > 3 else ""
                return _conflict("opening_full", f"{su.boat.name} has no spot left for {', '.join(full[:3])}{more}.")
            su.accepted_at, su.wants_opening = timezone.now(), False
            if not (su.race_id is None and su.event_id is None):    # taken on for this race: an earlier "out" is over
                CrewRaceStatus.objects.filter(signup=su).delete()
        if su.boat and su.status == "accepted" and changed:         # no longer theirs: others may still count on the race
            season.hold(su.boat)
        su.status, su.seen_by_skipper = data.status, True
        su.save(update_fields=["boat", "status", "seen_by_skipper", "accepted_at", "wants_opening"])
        if su.boat:
            season.share_answers(su)
            if su.status == "accepted":
                season.share_notices(su)
            season.hold(su.boat)
            season.sync_openings(su.boat)
    if su.boat and changed and su.status in ("accepted", "declined"):
        _tell_sailor_answer(su, su.boat)
    return {"ok": True}


@skipper_router.get("/skipper/boats/{boat_id}/roster")
def skipper_roster(request, boat_id: int):
    """The boat's regular crew and, for each upcoming race or outside event, who is in, out or still being asked.

    Regular crew are accepted sailors who offered for the boat in general. A sailor accepted for one race or event
    is on the roster for that one only. Everyone counts as in until they are asked (a week before) and say otherwise."""
    boat = _my_boat(request.user, boat_id)
    accepted = list(CrewSignup.objects.filter(boat=boat, status="accepted")
                    .select_related("race", "race__series", "event", "series"))
    off = season.called_off(accepted)
    targets = season.targets_for(boat)
    rows = spots.answers(accepted)
    postings = list(boat.crew_postings.filter(is_open=True).select_related("race", "event"))
    filled = spots.filled(postings)
    outs = {key for key, row in rows.items() if row.status == "out"}
    out = []
    for t in targets:
        crew = []
        rid, eid = t.ids
        sid = t.obj.series_id if rid else None
        listed = {su.id for group in spots.aboard(accepted, rid, eid, sid) for su in group}        # each person once
        for su in accepted:
            if su.id not in listed:
                continue
            row = rows.get((su.id, rid, eid))
            crew.append({"signup_id": su.id, "status": row.status if row else "in",
                         "answered_by": row.source if row else ""})
        regular_in = len(spots.aboard(accepted, rid, eid, sid, outs)[1])
        # an automatic opening is stored net of the regulars aboard; show the whole count so it reads "1 of 6 filled"
        openings = [{"id": p.id, "role": p.role, "spots": p.spots + (regular_in if spots.follows_roster(p) else 0),
                     "filled": filled[p.id] + (regular_in if spots.follows_roster(p) else 0), "auto": p.auto}
                    for p in postings if (p.race_id and t.kind == "race" and p.race_id == t.obj.pk)
                    or (p.event_id and t.kind == "event" and p.event_id == t.obj.pk)]
        size = season.size_for(boat, t)
        out.append({"key": t.key, "kind": t.kind, "label": t.label, "date": t.date, "crew": crew,
                    "size": size, "usual_size": season.crew_size(boat),
                    "in_count": sum(1 for c in crew if c["status"] == "in"), "openings": openings})
    return {"crew": [{"signup_id": su.id, "name": su.name, "email": su.email, "phone": su.phone,
                      "experience": su.experience, "kind": "season" if su.race_id is None and su.event_id is None else "race",
                      "race": _target_label(su), "called_off": off[su.id]} for su in accepted],
            "races": out}


@skipper_router.post("/skipper/signups/{pk}/targets/{key}")
def skipper_target_status(request, pk: int, key: str, data: RaceStatusIn):
    su = get_object_or_404(CrewSignup.objects.filter(boat__managers__user=request.user, status="accepted").distinct(),
                           pk=pk)
    t = season.target_from_key(key)
    if t is None:
        raise HttpError(404, "That race or event is not coming up")
    if not season.covers(su, t):
        raise HttpError(422, "This sailor is only crewing a different race")
    if data.boat_id != su.boat_id and (data.boat_id or su.left_boats):
        return _conflict(*SIGNUP_MOVED)
    try:
        if not season.answer(su, t, data.status, "skipper", data.over):
            return _conflict(*SIGNUP_MOVED)
    except season.PlaceFilled:                                  # the same question as for Accept
        return _conflict("opening_full", f"{su.boat.name} has no spot left for {t.label}.")
    log_event("crew_race_status", request, boat=su.boat_id, target=t.key, status=data.status)
    return {"ok": True}


class TargetSizeIn(Schema):
    size: int | None = Field(None, ge=1, le=30)           # None puts it back to the boat's usual crew size


@skipper_router.post("/skipper/boats/{boat_id}/targets/{key}/size")
def skipper_target_size(request, boat_id: int, key: str, data: TargetSizeIn):
    """Take more (or fewer) aboard for one race, for example more crew when it is windy. Openings follow."""
    boat = _my_boat(request.user, boat_id)
    t = season.target_from_key(key)
    if t is None:
        raise HttpError(404, "That race or event is not coming up")
    if data.size is None:
        CrewTargetSize.objects.filter(boat=boat, **t.filters).delete()
    else:
        CrewTargetSize.objects.update_or_create(boat=boat, **t.filters, defaults={"size": data.size})
    # saying how many to take puts an automatic opening the skipper had numbered back in step with the roster
    CrewPosting.objects.filter(boat=boat, auto=True, own_spots=True, **t.filters).update(own_spots=False)
    season.sync_openings(boat)
    return {"ok": True}


class EventEntryIn(Schema):
    entered: bool
    note: str = Field("", max_length=300)


class RacingIn(Schema):
    race_ids: list[int] = Field(max_length=500)
    racing: bool
    note: str = Field("", max_length=300)


@skipper_router.get("/skipper/boats/{boat_id}/races")
def skipper_races(request, boat_id: int):
    """Upcoming races grouped by series, with whether the boat is racing each (the committee's entry is the default)."""
    boat = _my_boat(request.user, boat_id)
    races = list(season.upcoming_races().order_by("series__name", "date", "number"))
    racing = season.racing_map(boat, races)
    groups: dict[int, dict] = {}
    for r in races:
        g = groups.setdefault(r.series_id, {"series_id": r.series_id, "series": r.series.name, "entered": racing[r.id]["entered"],
                                            "races": []})
        g["races"].append({"id": r.id, "label": _race_label(r), "date": r.date, "racing": racing[r.id]["racing"]})
    return list(groups.values())


@skipper_router.post("/skipper/boats/{boat_id}/races")
def skipper_set_racing(request, boat_id: int, data: RacingIn):
    """Select individual races or a whole series (send every race id of the series) as raced, or cancel them.
    Cancelling emails the crew who were counting on those races, once, and closes openings for them."""
    boat = _my_boat(request.user, boat_id)
    races = list(season.upcoming_races().filter(pk__in=data.race_ids))
    if len(races) != len(set(data.race_ids)):
        raise HttpError(404, "One of those races is not coming up")
    result = season.set_racing(boat, races, data.racing, data.note)
    log_event("crew_boat_racing", request, boat=boat.id, races=len(races), racing=data.racing)
    return result


@skipper_router.post("/skipper/boats/{boat_id}/notices/retry")
def skipper_retry_notices(request, boat_id: int):
    """Send again the "not racing" or "racing after all" emails that could not be sent, to those sailors only."""
    boat = _my_boat(request.user, boat_id)
    if not alerts.enabled():
        return _conflict("mail_off", "Email is turned off at the moment, so nobody was emailed. They are still on the list: try again "
                         "later, or contact them yourself.")
    return season.retry_notices(boat)


@skipper_router.get("/skipper/boats/{boat_id}/events")
def skipper_events(request, boat_id: int):
    """Upcoming events hosted by other clubs, with whether this boat is entering each."""
    boat = _my_boat(request.user, boat_id)
    _, mine, _ = season.sailing(boat)
    return [{"id": e.id, "label": e.label(), "date": e.date, "entered": e.id in mine} for e in season.upcoming_events()]


@skipper_router.post("/skipper/boats/{boat_id}/events/{event_id}")
def skipper_event_entry(request, boat_id: int, event_id: int, data: EventEntryIn):
    boat = _my_boat(request.user, boat_id)
    event = get_object_or_404(season.upcoming_events(), pk=event_id)
    result = season.set_sailing(boat, [season.Target("event", event)], data.entered, data.note)
    return {"ok": True, "notified": result["notified"], "failed": result["failed"]}


@skipper_router.post("/skipper/signups/mark-seen")
def skipper_mark_seen(request):
    CrewSignup.objects.filter(boat__managers__user=request.user, seen_by_skipper=False).update(seen_by_skipper=True)
    return {"ok": True}


# ---- race committee ---------------------------------------------------------------------------------------------
def _make_skipper(username: str, password: str, boat_ids: list[int], name: str = "", email: str = "") -> User:
    username = _need(username, "Username")
    if User.objects.filter(username__iexact=username).exists():
        raise HttpError(409, "That username is taken")
    boats = list(Boat.objects.filter(pk__in=set(boat_ids)))
    if len(boats) != len(set(boat_ids)):
        raise HttpError(404, "Boat not found")
    try:
        validate_password(password, User(username=username, first_name=name[:150], email=email))
    except ValidationError as e:
        raise HttpError(422, " ".join(e.messages))
    with transaction.atomic():
        user = User.objects.create_user(username=username, email=email, first_name=name[:150], password=password,
                                        is_staff=False, is_superuser=False)
        # a temporary password: the skipper must choose their own at first sign-in
        AccountProfile.objects.update_or_create(user=user, defaults={"role": "skipper", "must_change_password": True})
        BoatManager.objects.bulk_create([BoatManager(user=user, boat=b) for b in boats])
    return user


def _skipper_out(u: User) -> dict:
    return {"user_id": u.id, "username": u.username, "name": u.first_name, "email": u.email, "role": account_role(u),
            "external": hasattr(u, "external_identity"),
            "active": u.is_active, "boats": [{"id": m.boat_id, "name": m.boat.name} for m in u.managed_boats.all()]}


def _boat_managers():
    """Accounts that may be linked to boats: skippers and race committee (an account with no profile is rc), never
    crew. A person who signs in through Cognito starts as crew and becomes a skipper once linked, so they qualify."""
    return User.objects.filter(Q(auth_profile__role__in=("skipper", "rc")) | Q(auth_profile__isnull=True)
                               | Q(external_identity__isnull=False))


@manage_router.get("/crew/skippers")
def rc_skippers(request):
    qs = _boat_managers().prefetch_related("managed_boats__boat").order_by("username")
    return [_skipper_out(u) for u in qs]


@manage_router.post("/crew/skippers")
def rc_create_skipper(request, data: SkipperAccountIn):
    require_password_mode()
    user = _make_skipper(data.username, data.password, data.boat_ids, data.name, data.email)
    log_event("skipper_created", request, user.get_username(), by=request.user.get_username())
    return _skipper_out(user)


@manage_router.post("/crew/skippers/link")
def rc_link(request, data: LinkIn):
    user = get_object_or_404(_boat_managers(), pk=data.user_id)
    BoatManager.objects.get_or_create(user=user, boat=get_object_or_404(Boat, pk=data.boat_id))
    return _skipper_out(user)


@manage_router.post("/crew/skippers/unlink")
def rc_unlink(request, data: LinkIn):
    user = get_object_or_404(_boat_managers(), pk=data.user_id)
    BoatManager.objects.filter(user=user, boat_id=data.boat_id).delete()
    return _skipper_out(user)


@manage_router.get("/crew/skipper-requests")
def rc_requests(request):
    return [{"id": r.id, "name": r.name, "email": r.email, "boat_id": r.boat_id,
             "boat": r.boat.name if r.boat else r.boat_text, "message": r.message, "created": r.created_at}
            for r in SkipperRequest.objects.filter(status="pending").select_related("boat")]


@manage_router.post("/crew/skipper-requests/{pk}/approve")
def rc_approve(request, pk: int, data: ApproveIn):
    require_password_mode()
    req =get_object_or_404(SkipperRequest, pk=pk, status="pending")
    user = _make_skipper(data.username, data.password, data.boat_ids, req.name, req.email)
    req.status = "approved"
    req.save(update_fields=["status"])
    log_event("skipper_approved", request, user.get_username(), by=request.user.get_username())
    return _skipper_out(user)


@manage_router.get("/crew/boat-claims")
def rc_boat_claims(request):
    qs = BoatClaim.objects.filter(status="pending").select_related("user", "boat").order_by("created_at")
    return [{"id": c.id, "user_id": c.user_id, "name": c.user.first_name, "email": c.user.email,
             "boat_id": c.boat_id, "boat": c.boat.name, "sail_number": c.boat.sail_number, "created": c.created_at} for c in qs]


def _decide_claim(request, pk: int, approve: bool):
    claim = get_object_or_404(BoatClaim.objects.select_related("user", "boat"), pk=pk, status="pending")
    with transaction.atomic():
        claim.status = BoatClaim.Status.APPROVED if approve else BoatClaim.Status.REJECTED
        claim.decided_at = timezone.now()
        claim.save(update_fields=["status", "decided_at"])
        if approve:
            BoatManager.objects.get_or_create(user=claim.user, boat=claim.boat)
    log_event("boat_claim_approved" if approve else "boat_claim_rejected", request, claim.user.get_username(),
              by=request.user.get_username())
    return {"ok": True}


@manage_router.post("/crew/boat-claims/{pk}/approve")
def rc_claim_approve(request, pk: int):
    return _decide_claim(request, pk, True)


@manage_router.post("/crew/boat-claims/{pk}/reject")
def rc_claim_reject(request, pk: int):
    return _decide_claim(request, pk, False)


@manage_router.post("/crew/events/import")
def rc_import_events(request):
    from .events_sync import import_schedule
    result = import_schedule()
    log_event("crew_events_imported", request, request.user.get_username(), **{k: v for k, v in result.items() if k != "error"})
    if result.get("error"):
        raise HttpError(502, result["error"])
    return result


@manage_router.post("/crew/skipper-requests/{pk}/reject")
def rc_reject(request, pk: int):
    req = get_object_or_404(SkipperRequest, pk=pk, status="pending")
    req.status = "rejected"
    req.save(update_fields=["status"])
    return {"ok": True}


@manage_router.get("/crew/signups")
def rc_signups(request):
    rows = list(CrewSignup.objects.select_related("boat", "race", "race__series", "event", "series", "posting")[:500])
    off = season.called_off(rows)
    return [_signup_full(x, off) for x in rows]


@manage_router.delete("/crew/signups/{pk}")
def rc_delete_signup(request, pk: int):
    su = get_object_or_404(CrewSignup, pk=pk)
    if su.boat and su.status == "accepted":
        season.hold(su.boat)                                    # others may still count on the race
    su.delete()
    return {"ok": True}


@manage_router.get("/crew/postings")
def rc_postings(request):
    return [{**_posting_out(p), "boat": p.boat.name, "boat_id": p.boat_id}
            for p in CrewPosting.objects.filter(removed=False).select_related("boat", "race", "race__series")]


@manage_router.delete("/crew/postings/{pk}")
def rc_delete_posting(request, pk: int, rev: str = ""):
    return _delete_posting(lambda: get_object_or_404(CrewPosting, pk=pk, removed=False), rev)
