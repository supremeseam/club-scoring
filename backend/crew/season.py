"""Regular crew for a season: who is in or out of each race or outside event, the week-before emails, and opening
the spot to others when a regular cannot sail.

Timeline for a regular crew member (accepted for the boat with no single race), counted in days before the race:
  ASK_DAYS (7)       emailed "Can you sail this one?" with Yes / No links; their answer row is "waiting".
  NUDGE_DAYS (4)     emailed once more if still waiting.
  DEADLINE_DAYS (3)  still waiting: marked out, the spot is opened to everyone, the skipper is told.
A "No" at any time does the same straight away. A later "Yes" takes the spot back if nobody has filled it.
Sailors accepted for one specific race are confirmed by definition and are never asked.
Nothing here is sent unless CREW_MAIL_FROM is set.
"""
import hashlib
import hmac
import logging
from dataclasses import dataclass
from datetime import date, timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from boats.models import Boat
from racing.models import Race, Series, SeriesEntry

from . import alerts, spots
from .models import (BoatCrewInfo, BoatEvent, BoatRaceChoice, CrewPosting, CrewRaceStatus, CrewSignup,
                     CrewTargetSize, OutsideEvent)

log = logging.getLogger(__name__)
ASK_DAYS, NUDGE_DAYS, DEADLINE_DAYS = 7, 4, 3
SHOWN = 60                                      # targets listed on a boat's roster
POST_WITHIN_DAYS = 365                          # open spots are posted publicly for the whole season ahead


@dataclass(frozen=True)
class Target:
    kind: str                                   # "race" or "event"
    obj: object

    @property
    def key(self) -> str:
        return f"{self.kind}-{self.obj.pk}"

    @property
    def date(self) -> date:
        return self.obj.date

    @property
    def label(self) -> str:
        if self.kind == "race":
            return f"{self.obj.series.name} - Race {self.obj.number} ({self.obj.date:%b %d})"
        return self.obj.label()

    @property
    def filters(self) -> dict:
        return {"race": self.obj} if self.kind == "race" else {"event": self.obj}


def upcoming_races():
    return Race.objects.filter(status=Race.Status.SCHEDULED, date__gte=date.today()) \
        .exclude(series__status=Series.Status.DRAFT).select_related("series")


def upcoming_events():
    return OutsideEvent.objects.filter(active=True, date__gte=date.today())


def target_from_key(key: str) -> Target | None:
    kind, _, raw = (key or "").partition("-")
    if not raw.isdigit():
        return None
    if kind == "race":
        obj = upcoming_races().filter(pk=int(raw)).first()
    elif kind == "event":
        obj = upcoming_events().filter(pk=int(raw)).first()
    else:
        return None
    return Target(kind, obj) if obj else None


def targets_for(boat: Boat, limit: int | None = SHOWN) -> list[Target]:
    """The next races and outside events this boat is taking part in, soonest first."""
    accepted = CrewSignup.objects.filter(boat=boat, status="accepted")
    postings = boat.crew_postings.filter(is_open=True)
    entered = SeriesEntry.objects.filter(boat=boat, in_series=True).values("series_id")
    race_ids = set(accepted.exclude(race=None).values_list("race_id", flat=True))
    race_ids |= set(postings.exclude(race=None).values_list("race_id", flat=True))
    event_ids = set(accepted.exclude(event=None).values_list("event_id", flat=True))
    event_ids |= set(postings.exclude(event=None).values_list("event_id", flat=True))
    entries = dict(BoatEvent.objects.filter(boat=boat).values_list("event_id", "entered"))
    event_ids |= set(entries)
    event_ids -= {eid for eid, entered in entries.items() if not entered}      # pulled out, whoever had been accepted
    chosen = {c.race_id: c.racing for c in BoatRaceChoice.objects.filter(boat=boat)}
    race_ids |= {rid for rid, racing in chosen.items() if racing}
    races = upcoming_races().filter(Q(series_id__in=entered) | Q(pk__in=race_ids)).distinct() \
        .exclude(pk__in=[rid for rid, racing in chosen.items() if not racing])
    events = upcoming_events().filter(pk__in=event_ids)
    out = [Target("race", r) for r in races] + [Target("event", e) for e in events]
    out.sort(key=lambda t: (t.date, t.kind, t.obj.pk))
    return out[:limit]


def target_of(x) -> Target | None:
    """The race or event an opening or sign-up is for. None for the whole season or a series."""
    return Target("race", x.race) if x.race_id else Target("event", x.event) if x.event_id else None


def pulled_out(boat: Boat, t: Target | None) -> bool:
    """The skipper has said the boat is not sailing this one."""
    if t is None:
        return False
    if t.kind == "race":
        return BoatRaceChoice.objects.filter(boat=boat, race=t.obj, racing=False).exists()
    return BoatEvent.objects.filter(boat=boat, event=t.obj, entered=False).exists()


def pulled_out_targets(boat: Boat) -> list[Target]:
    """Upcoming races and events the skipper has said the boat is not sailing."""
    return ([Target("race", r) for r in upcoming_races().filter(boat_choices__boat=boat, boat_choices__racing=False)]
            + [Target("event", e) for e in upcoming_events().filter(boats__boat=boat, boats__entered=False)])


def called_off(signups) -> dict[int, str]:
    """For each sign-up, whether what it is for still stands: "event" when the race or event is off for everyone, "boat"
    when only their boat has pulled out (of every race left, for a series), otherwise "". The sign-up itself is kept."""
    signups = list(signups)
    boats = {su.boat_id for su in signups if su.boat_id}
    races = set(BoatRaceChoice.objects.filter(boat_id__in=boats, racing=False).values_list("boat_id", "race_id"))
    events = set(BoatEvent.objects.filter(boat_id__in=boats, entered=False).values_list("boat_id", "event_id"))
    left: dict[int, list[int]] = {}
    for sid, rid in upcoming_races().filter(series_id__in={su.series_id for su in signups if su.series_id}).values_list("series_id", "pk"):
        left.setdefault(sid, []).append(rid)
    out = {}
    for su in signups:
        if (su.race_id and su.race.status in (Race.Status.CANCELLED, Race.Status.ABANDONED)) or (su.event_id and not su.event.active):
            out[su.pk] = "event"
        elif su.race_id or su.event_id:
            out[su.pk] = "boat" if (su.boat_id, su.race_id) in races or (su.boat_id, su.event_id) in events else ""
        else:
            to_sail = left.get(su.series_id, [])
            out[su.pk] = "boat" if to_sail and all((su.boat_id, rid) in races for rid in to_sail) else ""
    return out


def regular_places(su: CrewSignup, t: Target) -> list[CrewSignup]:
    """The same person's places on this boat's regular crew that take in this race: for the season, a series, or both."""
    return [s for s in CrewSignup.objects.filter(boat=su.boat, status="accepted", email__iexact=su.email.strip(), race=None, event=None)
            .select_related("boat") if covers(s, t)]


def own_places(su: CrewSignup, t: Target):
    """Requests for this race alone on which the same person was also accepted. Those speak for them: they count once."""
    return CrewSignup.objects.filter(boat=su.boat, status="accepted", email__iexact=su.email.strip(), **t.filters)


def is_regular(su: CrewSignup) -> bool:
    return su.status == "accepted" and su.race_id is None and su.event_id is None


def covers(su: CrewSignup, t: Target) -> bool:
    """Whether this accepted sailor is on the boat's crew for this race or event."""
    return su.status == "accepted" and asked_for(su, t)


def asked_for(su: CrewSignup, t: Target) -> bool:
    """Whether what the sailor asked for takes in this race or event."""
    if su.race_id is None and su.event_id is None:
        if su.series_id is None:
            return True                                           # the whole season
        return t.kind == "race" and t.obj.series_id == su.series_id   # one series only
    return (t.kind == "race" and su.race_id == t.obj.pk) or (t.kind == "event" and su.event_id == t.obj.pk)


def row_for(su: CrewSignup, t: Target) -> CrewRaceStatus | None:
    return CrewRaceStatus.objects.filter(signup=su, **t.filters).first()


def status_of(su: CrewSignup, t: Target) -> str:
    row = row_for(su, t)
    return row.status if row else "in"


# ---- which races the boat is sailing ---------------------------------------------------------------------------
def racing_map(boat: Boat, races) -> dict[int, dict]:
    """For each race: is the boat racing it, and is that just the default from the committee's series entry?"""
    entered = set(SeriesEntry.objects.filter(boat=boat, in_series=True).values_list("series_id", flat=True))
    chosen = {c.race_id: c.racing for c in BoatRaceChoice.objects.filter(boat=boat)}
    return {r.id: {"racing": chosen.get(r.id, r.series_id in entered), "entered": r.series_id in entered}
            for r in races}


def set_racing(boat: Boat, races: list[Race], racing: bool, note: str = "") -> dict:
    """Mark races as sailed or cancelled by the boat. Cancelling emails the crew who were counting on it once, listing
    every race changed, and closes openings for those races. Returns how many changed and how many were emailed."""
    current = racing_map(boat, races)
    changed = [r for r in races if current[r.id]["racing"] != racing]
    for r in changed:
        _choose(boat, r, racing, current[r.id]["entered"])
    if changed and not racing:
        CrewPosting.objects.filter(boat=boat, race__in=changed, is_open=True).update(is_open=False)
    emailed = notify_crew_racing(boat, [Target("race", r) for r in changed], racing, note) if changed else 0
    return {"changed": len(changed), "notified": emailed}


def _choose(boat: Boat, race: Race, racing: bool, entered: bool) -> None:
    if racing and entered:                                      # back to the default: no override needed
        BoatRaceChoice.objects.filter(boat=boat, race=race).delete()
    else:                                                       # a cancellation is always kept, so nothing recruits for it
        BoatRaceChoice.objects.update_or_create(boat=boat, race=race, defaults={"racing": racing})


def sail_after_all(boat: Boat, t: Target | None) -> bool:
    """The skipper is recruiting for something the boat had pulled out of, so it is sailing it. True if that is a change:
    the crew who were told it was off then need to hear (notify_crew_racing, once the change is saved)."""
    if t is None or not pulled_out(boat, t):
        return False
    if t.kind == "race":
        _choose(boat, t.obj, True, racing_map(boat, [t.obj])[t.obj.pk]["entered"])
    else:
        BoatEvent.objects.filter(boat=boat, event=t.obj, entered=False).delete()
    return True


def notify_crew_racing(boat: Boat, targets: list[Target], racing: bool, note: str = "") -> int:
    """Tell the crew who were counting on these races that the boat is not racing them (or is, after all)."""
    if not targets or not alerts.enabled():
        return 0
    accepted = list(CrewSignup.objects.filter(boat=boat, status="accepted"))
    sent = 0
    for su in accepted:
        mine = [t for t in targets if covers(su, t) and status_of(su, t) != "out"]
        if not mine:
            continue
        lines = "\n".join(f"  - {t.label.rsplit(' (', 1)[0]}, {t.date:%A %B %d}" for t in sorted(mine, key=lambda t: t.date))
        if racing:
            subject, head = f"{boat.name} is racing after all", f"{boat.name} is racing these after all, so you are on the crew again:"
        else:
            subject, head = f"{boat.name} is not racing", f"{boat.name} will not be racing the following, so there is nothing to sail:"
        body = f"Hello {su.name},\n\n{head}\n{lines}\n"
        if note.strip():
            body += f"\nNote from the skipper: {note.strip()}\n"
        body += "\nNothing else to do. Your place on the crew for other races is unchanged.\n"
        if alerts.send_mail(su.email, subject, body):
            sent += 1
    return sent


# ---- links and email --------------------------------------------------------------------------------------------
def rsvp_token(signup_id: int, key: str) -> str:
    msg = f"crew-rsvp:{signup_id}:{key}".encode()
    return hmac.new(settings.SECRET_KEY.encode(), msg, hashlib.sha256).hexdigest()[:40]


def rsvp_ok(signup_id: int, key: str, token: str) -> bool:
    return hmac.compare_digest(rsvp_token(signup_id, key), token or "")


def rsvp_link(su: CrewSignup, t: Target) -> str:
    return f"{settings.PUBLIC_URL}/crew/rsvp?s={su.pk}&r={t.key}&t={rsvp_token(su.pk, t.key)}"


def skipper_email(boat: Boat) -> str:
    info = BoatCrewInfo.objects.filter(boat=boat).first()
    if info and info.contact_email:
        return info.contact_email
    if boat.contact_email:
        return boat.contact_email
    for m in boat.managers.select_related("user"):
        if m.user.email:
            return m.user.email
    return ""


def _when(t: Target) -> str:
    return f"{t.label.rsplit(' (', 1)[0]}, {t.date:%A %B %d}"


def ask_crew(su: CrewSignup, t: Target, nudge: bool = False) -> bool:
    deadline = t.date - timedelta(days=DEADLINE_DAYS)
    body = (f"Hello {su.name},\n\n"
            f"{'A reminder: ' if nudge else ''}{su.boat.name} is racing {_when(t)} and you are on the regular crew.\n\n"
            f"Can you sail it? Please answer by {deadline:%A %B %d}:\n{rsvp_link(su, t)}\n\n"
            f"If we do not hear from you by then, your spot is opened to other sailors so the boat is not left short.\n")
    subject = f"{'Reminder: ' if nudge else ''}Can you sail {su.boat.name} on {t.date:%b %d}?"
    return alerts.send_mail(su.email, subject, body)


def tell_skipper(su: CrewSignup, t: Target, text: str) -> None:
    to = skipper_email(su.boat)
    if to:
        alerts.send_mail(to, f"{su.boat.name}: crew change for {t.date:%b %d}",
                         f"{text}\n\nSee the roster: {settings.PUBLIC_URL}/skipper\n")


# ---- answering and opening spots ------------------------------------------------------------------------------
def _auto_posting(boat: Boat, t: Target) -> CrewPosting | None:
    return CrewPosting.objects.filter(boat=boat, auto=True, **t.filters).order_by("id").first()


def crew_size(boat: Boat) -> int | None:
    info = BoatCrewInfo.objects.filter(boat=boat).first()
    return info.crew_size if info and info.crew_size else None


def size_for(boat: Boat, t: Target, default: int | None = None) -> int | None:
    """How many the boat takes for this race: the one-off override (windy day), else the usual crew size."""
    over = CrewTargetSize.objects.filter(boat=boat, **t.filters).first()
    return over.size if over else (default if default is not None else crew_size(boat))


def full_for(su: CrewSignup, boat: Boat) -> list[str]:
    """What this sailor would be one too many for, by name; empty when there is room or the skipper never said how many.

    Regular crew sail many races, so each race and event they would sail is checked: not the ones they are out of, or are
    aboard for already."""
    t = target_of(su)
    if t is not None:
        room = spots.room_for(su, boat)
        return [t.label] if room is not None and room <= 0 else []
    accepted = list(CrewSignup.objects.filter(boat=boat, status="accepted"))
    outs, me, size = spots.outs_of([*accepted, su]), spots.person(su), crew_size(boat)
    sizes = {(x.race_id, x.event_id): x.size for x in CrewTargetSize.objects.filter(boat=boat)}
    postings = list(CrewPosting.objects.filter(boat=boat, removed=False))
    taken = spots.filled(postings)

    def left(ps):
        return sum(max(0, p.spots - taken[p.id]) for p in ps)
    general = [p for p in postings if p.race_id is None and p.event_id is None]
    asked = [p for p in general if p.id == su.posting_id] or [p for p in general if p.is_open]
    full = ["the whole season"] if asked and left(asked) <= 0 else []
    targets = [t for t in targets_for(boat, limit=None) if asked_for(su, t)]
    for t in targets:
        rid, eid = (t.obj.pk, None) if t.kind == "race" else (None, t.obj.pk)
        single, regular = spots.aboard(accepted, rid, eid, t.obj.series_id if rid else None, outs)
        if me in {spots.person(s) for s in single + regular} | spots.said_no([*accepted, su], rid, eid, outs):
            continue
        here = [p for p in postings if p.is_open and (p.race_id, p.event_id) == (rid, eid)]
        if size and not any(p.own_spots for p in here):
            room = max(sizes.get((rid, eid), size) - 1 - len(single) - len(regular), left(here))
        else:                                                   # the number the skipper put on the openings is all there is
            room = left(here) if here else None
        if room is not None and room <= 0:
            full.append(t.label)
    if size and not targets and not asked:                      # nothing on the calendar yet: the crew list itself
        regulars = spots.one_each(s for s in accepted if is_regular(s) and s.series_id in (None, su.series_id))
        if len(regulars) >= size - 1 and me not in {spots.person(s) for s in regulars}:
            full.append("the whole season")
    return full


def sync_openings(boat: Boat) -> int:
    """Keep the boat's automatic opening for each race or event in step with who is aboard.

    When the boat has a crew size: open spots = the size, minus the skipper, minus regular crew who are in (or still
    being asked), minus the places in openings the skipper posted by hand. A regular who says no, or does not answer,
    frees a spot; recruiting one takes it away. The opening is posted once the race is within POST_WITHIN_DAYS. Boats
    with no crew size set use manual openings only. What the skipper changed on an automatic opening is left alone:
    closed or deleted stays so, and so do their own notes and number of spots."""
    size = crew_size(boat)
    if not size or not boat.active:
        return 0
    today = date.today()
    accepted = list(CrewSignup.objects.filter(boat=boat, status="accepted"))
    outs = spots.outs_of(accepted)
    new_posts = []
    for t in targets_for(boat):
        if (t.date - today).days > POST_WITHIN_DAYS:
            continue
        rid, eid = (t.obj.pk, None) if t.kind == "race" else (None, t.obj.pk)
        single, regular = spots.aboard(accepted, rid, eid, t.obj.series_id if rid else None, outs)
        here = list(CrewPosting.objects.filter(boat=boat, removed=False, **t.filters))
        free = max(0, (size_for(boat, t, size) or size) - 1 - len(regular) - spots.set_aside(here, single))
        post = _auto_posting(boat, t)
        note = f"Crew aboard so far: {len(regular)} regular, plus the skipper."
        if post is None:
            if free > 0:
                new_posts.append(CrewPosting.objects.create(boat=boat, role="Crew", spots=free, auto=True, is_open=True,
                                                            notes=note, **t.filters))
        elif post.own_spots and not post.removed:                   # their number, but open again once the boat is back
            if post.spots and not post.is_open and not post.closed_by_skipper:
                post.is_open = True
                post.save(update_fields=["is_open"])
                post.alerts_sent.all().delete()
                new_posts.append(post)
        elif not post.removed:
            is_open = free > 0 and not post.closed_by_skipper
            reopened = is_open and not post.is_open
            post.spots, post.is_open = free, is_open
            if not post.own_notes:
                post.notes = note
            post.save(update_fields=["spots", "is_open", "notes"])
            if reopened:
                post.alerts_sent.all().delete()                     # a spot opened again: tell people once more
                new_posts.append(post)
    alerts.notify_postings_later(new_posts)
    return len(new_posts)


def release_spot(su: CrewSignup, t: Target) -> bool:
    """Open one spot on the boat for this race or event, and tell opted-in sailors. False if the skipper does not want
    one: they closed or deleted the opening, or the boat is not sailing."""
    if pulled_out(su.boat, t) or not su.boat.active:
        return False
    post = _auto_posting(su.boat, t)
    if post is not None and (post.removed or post.closed_by_skipper):
        return False
    if crew_size(su.boat):
        return not (post and post.own_spots)                     # sync_openings works out the spots from who is aboard
    if post is None:
        post = CrewPosting.objects.create(boat=su.boat, role="Crew", spots=1, auto=True, is_open=True,
                                          notes="A regular crew member cannot make this one.", **t.filters)
        alerts.notify_posting_later(post)
    else:
        reopened = not post.is_open
        post.spots, post.is_open = post.spots + 1, True
        post.save(update_fields=["spots", "is_open"])
        if reopened:
            post.alerts_sent.all().delete()
            alerts.notify_posting_later(post)
    return True


def take_back_spot(su: CrewSignup, t: Target) -> None:
    """The sailor can sail after all: remove the spot we opened if nobody has taken it yet."""
    if crew_size(su.boat):
        return
    with transaction.atomic():
        post = _auto_posting(su.boat, t)
        if post is None or post.removed or post.spots < 1:
            return
        taken = CrewSignup.objects.filter(boat=su.boat, status="accepted").filter(
            Q(posting=post) | Q(posting__isnull=True, **t.filters)).count()
        if post.spots - 1 < taken:
            return                                               # already filled: the skipper decides what to do
        told = []
        if post.spots == 1 and not post.signups.exists():
            post.delete()
        else:
            post.spots -= 1
            if post.spots == 0:
                post.is_open = False
                told = close_requests(post)
            post.save(update_fields=["spots", "is_open"])
    tell_opening_gone(told)


def close_requests(post: CrewPosting) -> list[CrewSignup]:
    """The opening is gone: close the requests still waiting on it. Crew already accepted stay on the boat."""
    waiting = list(post.signups.filter(status="pending").select_related("boat", "race", "race__series", "event", "series"))
    for su in waiting:
        su.status, su.wants_opening = CrewSignup.Status.DECLINED, False
        su.save(update_fields=["status", "wants_opening"])
    return waiting


def tell_opening_gone(signups: list[CrewSignup]) -> None:
    for su in signups:
        when = su.race.date if su.race_id else su.event.date if su.event_id else None
        if when and when < date.today():
            continue
        what = f" for {_when(Target('race', su.race) if su.race_id else Target('event', su.event))}" if when else ""
        alerts.send_mail(su.email, f"{su.boat.name}: that opening is gone",
                         f"Hello {su.name},\n\nThe opening you asked about on {su.boat.name}{what} is no longer available, "
                         f"so your request has been closed.\n\nOther boats may need crew: {settings.PUBLIC_URL}/crew\n")


def remove_opening(post: CrewPosting) -> None:
    """Delete an opening as far as anyone can see. The row stays, so accepted crew keep their place, race and role."""
    with transaction.atomic():
        post.is_open, post.closed_by_skipper, post.removed = False, True, True
        post.save(update_fields=["is_open", "closed_by_skipper", "removed"])
        waiting = close_requests(post)
        sync_openings(post.boat)
    tell_opening_gone(waiting)


def tell_waiting_sailors() -> int:
    """Sailors whose offer reached no skipper were promised an email when an opening turns up. Send it, once, for the
    first opening that fits, and tell that boat's skipper someone is waiting. Run from the hourly job, so it does not
    matter how the opening came about: posted, reopened, or a place freed. Returns how many sailors were told."""
    if not alerts.enabled():
        return 0
    told = 0
    for su in CrewSignup.objects.filter(wants_opening=True, status="pending").select_related(
            "boat", "race", "race__series", "event", "series").order_by("id"):
        post = next(iter(spots.openings_for(su)), None)
        if post is None or not CrewSignup.objects.filter(pk=su.pk, wants_opening=True).update(wants_opening=False):
            continue                                             # claimed first, so two runs never send it twice
        t = Target("race", post.race) if post.race_id else Target("event", post.event) if post.event_id else None
        what = _when(t) if t else "any race this season"
        # no name from the form here: nobody has confirmed this address belongs to the person who typed it
        body = (f"Hello,\n\nYou offered to crew, and {post.boat.name} now has an opening for {what}.\n\n"
                + ("The skipper can see your request and will answer it.\n\n" if su.boat_id else
                   f"The skipper can see your offer. To ask for this opening yourself, go to the crew board: {settings.PUBLIC_URL}/crew\n\n") +
                f"This is the only email of this kind about that offer. To withdraw it, sign in with this email "
                f"address: {settings.PUBLIC_URL}/crew/my\n")
        if not alerts.send_mail(su.email, f"{post.boat.name} has an opening for crew", body):
            CrewSignup.objects.filter(pk=su.pk).update(wants_opening=True)     # try again next hour
            continue
        told += 1
        to = skipper_email(post.boat)
        if to and post.boat.managers.exists():
            alerts.send_mail(to, f"{post.boat.name}: a sailor is waiting to crew",
                             f"A sailor has offered to crew, and {post.boat.name} has an opening for {what}.\n\n"
                             f"Sign in to see who it is and answer: {settings.PUBLIC_URL}/skipper\n")
    log.info("waiting sailors told about an opening: %s", told)
    return told


def answer(su: CrewSignup, t: Target, status: str, source: str) -> CrewRaceStatus:
    """Record in/out. A regular sailor's "out" from the sailor or the deadline opens a spot; a later "in" takes it back.
    Someone on the regular crew twice (for the season and for a series) gives one answer for both."""
    row, _ = CrewRaceStatus.objects.get_or_create(signup=su, defaults={"status": "in"}, **t.filters)
    was_released, was = row.released, row.status
    row.status, row.source = status, source
    if status == "out" and source in ("crew", "timeout") and is_regular(su) and was != "out" and not row.released:
        # their no covers a request for this race alone as well; its opening, if it had one, has the place back
        back = [s.posting for s in own_places(su, t).select_related("posting") if s.posting and not s.posting.removed]
        own_places(su, t).update(status=CrewSignup.Status.WITHDRAWN)
        row.released = not back and release_spot(su, t)
        tell_skipper(su, t, f"{su.name} cannot sail {_when(t)}"
                            f"{' (no answer to the reminder)' if source == 'timeout' else ''}."
                            + (" A spot has been opened for other crew." if row.released or any(p.is_open for p in back) else ""))
    elif status == "in" and was_released:
        take_back_spot(su, t)
        row.released = False
        tell_skipper(su, t, f"{su.name} can sail {_when(t)} after all. The opened spot was removed if nobody had taken it.")
    row.save()
    if is_regular(su):
        for other in regular_places(su, t):
            if other.pk != su.pk:
                CrewRaceStatus.objects.update_or_create(signup=other, **t.filters, defaults={
                    "status": row.status, "source": row.source, "released": row.released})
    sync_openings(su.boat)
    return row


def run_reminders(today: date | None = None) -> dict:
    """The scheduled job. Safe to run as often as you like: every step happens once per sailor and race."""
    today = today or date.today()
    counts = {"asked": 0, "nudged": 0, "released": 0}
    for boat in Boat.objects.filter(crew_info__crew_size__isnull=False).distinct():
        sync_openings(boat)                                      # posts spots as races come within the window
    if not alerts.enabled():
        return counts
    regulars = list(CrewSignup.objects.filter(status="accepted", race=None, event=None, boat__isnull=False)
                    .select_related("boat"))
    by_boat: dict[int, list[Target]] = {}
    for su in regulars:
        targets = by_boat.setdefault(su.boat_id, targets_for(su.boat))
        for t in targets:
            days = (t.date - today).days
            if days > ASK_DAYS or not covers(su, t):
                continue
            row = row_for(su, t)
            if own_places(su, t).exists():
                continue
            if row is None:
                if days > DEADLINE_DAYS and ask_crew(su, t):
                    CrewRaceStatus.objects.create(signup=su, status="waiting", source="asked",
                                                  asked_at=timezone.now(), **t.filters)
                    counts["asked"] += 1
                continue
            if row.status != "waiting":
                continue
            if days <= DEADLINE_DAYS:
                answer(su, t, "out", "timeout")
                counts["released"] += 1
            elif days <= NUDGE_DAYS and row.nudged_at is None and ask_crew(su, t, nudge=True):
                row.nudged_at = timezone.now()
                row.save(update_fields=["nudged_at"])
                counts["nudged"] += 1
    log.info("crew reminders: %s", counts)
    return counts
