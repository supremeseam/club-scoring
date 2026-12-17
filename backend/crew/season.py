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
from django.db.models import Q
from django.utils import timezone

from boats.models import Boat
from racing.models import Race, Series, SeriesEntry

from . import alerts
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


def targets_for(boat: Boat) -> list[Target]:
    """The next races and outside events this boat is taking part in, soonest first."""
    accepted = CrewSignup.objects.filter(boat=boat, status="accepted")
    postings = boat.crew_postings.filter(is_open=True)
    entered = SeriesEntry.objects.filter(boat=boat, in_series=True).values("series_id")
    race_ids = set(accepted.exclude(race=None).values_list("race_id", flat=True))
    race_ids |= set(postings.exclude(race=None).values_list("race_id", flat=True))
    event_ids = set(accepted.exclude(event=None).values_list("event_id", flat=True))
    event_ids |= set(postings.exclude(event=None).values_list("event_id", flat=True))
    event_ids |= set(BoatEvent.objects.filter(boat=boat).values_list("event_id", flat=True))
    chosen = {c.race_id: c.racing for c in BoatRaceChoice.objects.filter(boat=boat)}
    race_ids |= {rid for rid, racing in chosen.items() if racing}
    races = upcoming_races().filter(Q(series_id__in=entered) | Q(pk__in=race_ids)).distinct() \
        .exclude(pk__in=[rid for rid, racing in chosen.items() if not racing])
    events = upcoming_events().filter(pk__in=event_ids)
    out = [Target("race", r) for r in races] + [Target("event", e) for e in events]
    out.sort(key=lambda t: (t.date, t.kind, t.obj.pk))
    return out[:SHOWN]


def is_regular(su: CrewSignup) -> bool:
    return su.status == "accepted" and su.race_id is None and su.event_id is None


def covers(su: CrewSignup, t: Target) -> bool:
    """Whether this accepted sailor is on the boat's crew for this race or event."""
    if su.status != "accepted":
        return False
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
        if racing == current[r.id]["entered"]:                  # back to the default: no override needed
            BoatRaceChoice.objects.filter(boat=boat, race=r).delete()
        else:
            BoatRaceChoice.objects.update_or_create(boat=boat, race=r, defaults={"racing": racing})
    if changed and not racing:
        CrewPosting.objects.filter(boat=boat, race__in=changed, is_open=True).update(is_open=False)
    emailed = notify_crew_racing(boat, [Target("race", r) for r in changed], racing, note) if changed else 0
    return {"changed": len(changed), "notified": emailed}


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


def sync_openings(boat: Boat) -> int:
    """Keep the boat's automatic opening for each race or event in step with who is aboard.

    When the boat has a crew size: open spots = the size, minus the skipper, minus regular crew who are in (or still
    being asked). A regular who says no, or does not answer, frees a spot; recruiting one takes it away. The opening is
    posted once the race is within POST_WITHIN_DAYS. Boats with no crew size set use manual openings only."""
    size = crew_size(boat)
    if not size:
        return 0
    today = date.today()
    regulars = list(CrewSignup.objects.filter(boat=boat, status="accepted", race=None, event=None))
    rows = {(x.signup_id, x.race_id, x.event_id): x.status for x in CrewRaceStatus.objects.filter(signup__in=regulars)}
    new_posts = []
    for t in targets_for(boat):
        if (t.date - today).days > POST_WITHIN_DAYS:
            continue
        rid, eid = (t.obj.pk, None) if t.kind == "race" else (None, t.obj.pk)
        aboard = sum(1 for su in regulars if covers(su, t) and rows.get((su.id, rid, eid), "in") != "out")
        spots = max(0, (size_for(boat, t, size) or size) - 1 - aboard)
        post = _auto_posting(boat, t)
        note = f"Crew aboard so far: {aboard} regular, plus the skipper."
        if post is None:
            if CrewPosting.objects.filter(boat=boat, auto=False, is_open=True, **t.filters).exists():
                continue                                          # the skipper already posted this one by hand
            if spots > 0:
                new_posts.append(CrewPosting.objects.create(boat=boat, role="Crew", spots=spots, auto=True, is_open=True,
                                                            notes=note, **t.filters))
        else:
            reopened = spots > 0 and not post.is_open
            post.spots, post.is_open, post.notes = spots, spots > 0, note
            post.save(update_fields=["spots", "is_open", "notes"])
            if reopened:
                post.alerts_sent.all().delete()                     # a spot opened again: tell people once more
                new_posts.append(post)
    alerts.notify_postings_later(new_posts)
    return len(new_posts)


def release_spot(su: CrewSignup, t: Target) -> None:
    """Open one spot on the boat for this race or event, and tell opted-in sailors."""
    if crew_size(su.boat):
        return                                                   # sync_openings works out the spots from who is aboard
    post = _auto_posting(su.boat, t)
    if post is None:
        post = CrewPosting.objects.create(boat=su.boat, role="Crew", spots=1, auto=True, is_open=True,
                                          notes="A regular crew member cannot make this one.", **t.filters)
        alerts.notify_posting_later(post)
    else:
        post.spots, post.is_open = post.spots + 1, True
        post.save(update_fields=["spots", "is_open"])


def take_back_spot(su: CrewSignup, t: Target) -> None:
    """The sailor can sail after all: remove the spot we opened if nobody has taken it yet."""
    if crew_size(su.boat):
        return
    post = _auto_posting(su.boat, t)
    if post is None:
        return
    taken = CrewSignup.objects.filter(boat=su.boat, status="accepted").filter(
        Q(posting=post) | Q(posting__isnull=True, **t.filters)).count()
    if post.spots - 1 >= taken:
        if post.spots - 1 == 0:
            post.delete()
        else:
            post.spots -= 1
            post.save(update_fields=["spots"])
    # if the spot is already filled we leave it: the skipper decides what to do


def answer(su: CrewSignup, t: Target, status: str, source: str) -> CrewRaceStatus:
    """Record in/out. A regular sailor's "out" from the sailor or the deadline opens a spot; a later "in" takes it back."""
    row, _ = CrewRaceStatus.objects.get_or_create(signup=su, defaults={"status": "in"}, **t.filters)
    was_released = row.released
    row.status, row.source = status, source
    if status == "out" and source in ("crew", "timeout") and is_regular(su) and not row.released:
        release_spot(su, t)
        row.released = True
        tell_skipper(su, t, f"{su.name} cannot sail {_when(t)}"
                            f"{' (no answer to the reminder)' if source == 'timeout' else ''}."
                            " A spot has been opened for other crew.")
    elif status == "in" and was_released:
        take_back_spot(su, t)
        row.released = False
        tell_skipper(su, t, f"{su.name} can sail {_when(t)} after all. The opened spot was removed if nobody had taken it.")
    row.save()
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
