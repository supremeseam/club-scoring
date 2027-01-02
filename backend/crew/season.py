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

from django.utils import timezone

from boats.models import Boat
from racing.models import Race, Series, SeriesEntry

from . import alerts, spots
from .models import (BoatCrewInfo, BoatEvent, BoatRaceChoice, CrewPosting, CrewRaceStatus, CrewSignup,
                     CrewTargetSize, OutsideEvent, UnsentNotice)

log = logging.getLogger(__name__)
ASK_DAYS, NUDGE_DAYS, DEADLINE_DAYS = 7, 4, 3
NOT_SAILED = (Race.Status.CANCELLED, Race.Status.ABANDONED)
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

    @property
    def ids(self) -> tuple[int | None, int | None]:
        return (self.obj.pk, None) if self.kind == "race" else (None, self.obj.pk)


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


def sailing(boat: Boat) -> tuple[set[int], set[int], set[int]]:
    """(race ids, event ids, series ids entered by the committee) the boat is taking part in: the one answer behind the
    roster, the tick boxes, openings and emails.

    What the skipper said about a race or event always wins. Otherwise the boat is sailing the series it is entered in,
    and whatever it has an open opening or accepted crew for."""
    entered = set(SeriesEntry.objects.filter(boat=boat, in_series=True).values_list("series_id", flat=True))
    accepted = CrewSignup.objects.filter(boat=boat, status="accepted")
    postings = boat.crew_postings.filter(is_open=True)
    races = {pk for qs in (accepted, postings) for pk in qs.exclude(race=None).values_list("race_id", flat=True)}
    events = {pk for qs in (accepted, postings) for pk in qs.exclude(event=None).values_list("event_id", flat=True)}
    races |= set(upcoming_races().filter(series_id__in=entered).values_list("pk", flat=True))
    for ids, said in ((races, BoatRaceChoice.objects.filter(boat=boat).values_list("race_id", "racing")),
                      (events, BoatEvent.objects.filter(boat=boat).values_list("event_id", "entered"))):
        for pk, yes in said:
            (ids.add if yes else ids.discard)(pk)
    return races, events, entered


def targets_for(boat: Boat, limit: int | None = SHOWN) -> list[Target]:
    """The next races and outside events this boat is taking part in, soonest first."""
    races, events, _ = sailing(boat)
    out = [Target("race", r) for r in upcoming_races().filter(pk__in=races)] + [Target("event", e) for e in upcoming_events().filter(pk__in=events)]
    out.sort(key=lambda t: (t.date, t.kind, t.obj.pk))
    return out[:limit]


def is_sailing(boat: Boat, t: Target) -> bool:
    races, events, _ = sailing(boat)
    return t.obj.pk in (races if t.kind == "race" else events)


def hold(boat: Boat, closing: Target | None = None) -> None:
    """Ending recruitment is not pulling out. Write down that the boat is sailing whatever only an opening or an accepted
    sailor says it is, if anyone is counting on it, so that it stays when that goes. Called before openings and crew
    change, and hourly. `closing`: an opening being closed, whose race stays even with nobody aboard yet."""
    _, _, entered = sailing(boat)
    said = {("race", pk) for pk in BoatRaceChoice.objects.filter(boat=boat).values_list("race_id", flat=True)}
    said |= {("event", pk) for pk in BoatEvent.objects.filter(boat=boat).values_list("event_id", flat=True)}
    implied = [t for t in targets_for(boat, limit=None)
               if (t.kind, t.obj.pk) not in said and not (t.kind == "race" and t.obj.series_id in entered)]
    if not implied:
        return
    accepted = list(CrewSignup.objects.filter(boat=boat, status="accepted"))
    outs = spots.outs_of(accepted)
    for t in implied:
        if t == closing or any(spots.aboard(accepted, *t.ids, t.obj.series_id if t.kind == "race" else None, outs)):
            _choose(boat, t, True, False)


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
    """For each sign-up, whether what it is for still stands: "event" when the race, event or whole series is off for
    everyone, "over" when a series has no race left to sail, "boat" when only their boat has pulled out (of every race
    left, for a series), otherwise "". A series with no dates yet still stands. The sign-up itself is kept."""
    signups = list(signups)
    boats = {su.boat_id for su in signups if su.boat_id}
    races = set(BoatRaceChoice.objects.filter(boat_id__in=boats, racing=False).values_list("boat_id", "race_id"))
    events = set(BoatEvent.objects.filter(boat_id__in=boats, entered=False).values_list("boat_id", "event_id"))
    wanted = {su.series_id for su in signups if su.series_id}
    left: dict[int, list[int]] = {}
    for sid, rid in Race.objects.filter(series_id__in=wanted, status=Race.Status.SCHEDULED, date__gte=date.today()).values_list("series_id", "pk"):
        left.setdefault(sid, []).append(rid)
    ended = {}
    for sid, status in Race.objects.filter(series_id__in=wanted).exclude(series_id__in=left).order_by().values_list("series_id", "status").distinct():
        if status not in NOT_SAILED or sid not in ended:
            ended[sid] = "event" if status in NOT_SAILED else "over"
    for sid in Series.objects.filter(pk__in=wanted - set(left) - set(ended), status=Series.Status.COMPLETE).values_list("pk", flat=True):
        ended[sid] = "over"
    out = {}
    for su in signups:
        if (su.race_id and su.race.status in NOT_SAILED) or (su.event_id and not su.event.active):
            out[su.pk] = "event"
        elif su.race_id or su.event_id:
            out[su.pk] = "boat" if (su.boat_id, su.race_id) in races or (su.boat_id, su.event_id) in events else ""
        else:
            to_sail = left.get(su.series_id, [])
            out[su.pk] = ended.get(su.series_id) or ("boat" if to_sail and all((su.boat_id, rid) in races for rid in to_sail) else "")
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


def places_of(su: CrewSignup) -> list[CrewSignup]:
    """Every way the same person is on this boat's crew."""
    return list(CrewSignup.objects.filter(boat=su.boat, status="accepted", email__iexact=su.email.strip()).select_related("boat"))


def attendance(places: list[CrewSignup], rows: dict, t: Target) -> tuple[str, bool] | None:
    """(in, out or waiting; whether they were accepted for this one by itself) for one person. None if they are not on the
    crew for it. The one rule behind the roster, the reminder, the sailor's own list and the emails: being accepted for a
    race by itself speaks for them before the regular crew. `rows` is spots.answers."""
    place = next(iter(sorted((s for s in places if covers(s, t)), key=is_regular)), None)
    if place is None:
        return None
    row = rows.get((place.pk, *t.ids))
    return row.status if row else "in", not is_regular(place)


def standing(su: CrewSignup, t: Target) -> tuple[str, bool]:
    places = places_of(su)
    return attendance(places, spots.answers(places), t) or ("in", False)


def status_of(su: CrewSignup, t: Target) -> str:
    return standing(su, t)[0]


def share_answers(su: CrewSignup) -> None:
    """Someone already on the regular crew joined it a second way: what they said, or were asked, goes for both, and stays
    if either request ends."""
    if not is_regular(su):
        return
    places = [s for s in CrewSignup.objects.filter(boat=su.boat, status="accepted", email__iexact=su.email.strip(), race=None, event=None)]
    for (pk, _, _), row in spots.answers(places).items():
        t = target_of(row)
        if pk == su.pk and row.signup_id != su.pk and covers(su, t):
            _write(su, t, row)


def _write(su: CrewSignup, t: Target, like: CrewRaceStatus) -> None:
    CrewRaceStatus.objects.update_or_create(signup=su, **t.filters, defaults={
        k: getattr(like, k) for k in ("status", "source", "asked_at", "nudged_at", "released")})


# ---- which races the boat is sailing ---------------------------------------------------------------------------
def racing_map(boat: Boat, races) -> dict[int, dict]:
    """For each race: is the boat racing it, and did the committee enter it in the series?"""
    racing, _, entered = sailing(boat)
    return {r.id: {"racing": r.id in racing, "entered": r.series_id in entered} for r in races}


def set_sailing(boat: Boat, targets: list[Target], on: bool, note: str = "") -> dict:
    """The skipper says the boat is, or is not, sailing these. Cancelling emails the crew who were counting on it once,
    listing everything changed, and closes the openings. Saying the same again changes and sends nothing."""
    with transaction.atomic():
        races, events, entered = sailing(boat)
        before = {"race": races, "event": events}
        changed = [t for t in targets if (t.obj.pk in before[t.kind]) != on]
        back = [t for t in targets if on and pulled_out(boat, t)]
        for t in targets:
            if t in changed or not on:                          # a no is always kept, so nothing recruits for it later
                _choose(boat, t, on, t.kind == "race" and t.obj.series_id in entered)
            if not on:
                CrewPosting.objects.filter(boat=boat, is_open=True, **t.filters).update(is_open=False)
        sync_openings(boat)
    # an event ticked for the first time is news to nobody: only one the crew were told was off
    told = notify_crew_racing(boat, [t for t in changed if t.kind == "race" or not on or t in back], on, note) if changed else {"notified": 0, "failed": 0}
    return {"changed": len(changed), **told}


def set_racing(boat: Boat, races: list[Race], racing: bool, note: str = "") -> dict:
    return set_sailing(boat, [Target("race", r) for r in races], racing, note)


def _choose(boat: Boat, t: Target, on: bool, entered: bool) -> None:
    if t.kind == "event":
        BoatEvent.objects.update_or_create(boat=boat, event=t.obj, defaults={"entered": on})
    elif on and entered:                                        # back to the default: no override needed
        BoatRaceChoice.objects.filter(boat=boat, race=t.obj).delete()
    else:
        BoatRaceChoice.objects.update_or_create(boat=boat, race=t.obj, defaults={"racing": on})


def sail_after_all(boat: Boat, t: Target | None) -> bool:
    """The skipper is recruiting for something the boat had pulled out of, so it is sailing it. True if that is a change:
    the crew who were told it was off then need to hear (notify_crew_racing, once the change is saved)."""
    if t is None or not pulled_out(boat, t):
        return False
    _choose(boat, t, True, t.kind == "race" and SeriesEntry.objects.filter(boat=boat, series=t.obj.series_id, in_series=True).exists())
    return True


def notify_crew_racing(boat: Boat, targets: list[Target], racing: bool, note: str = "", only: str = "") -> dict:
    """Tell the crew who were counting on these races that the boat is not racing them (or is, after all): one email per
    person, however many ways they are on the crew. Returns how many were emailed and how many could not be, whom
    retry_notices can try again (`only` one person, then)."""
    out = {"notified": 0, "failed": 0}
    if not only:                                                # whatever was still to be said about these is out of date
        for t in targets:
            UnsentNotice.objects.filter(boat=boat, **t.filters).delete()
    if not targets or not alerts.enabled():
        return out
    accepted = list(CrewSignup.objects.filter(boat=boat, status="accepted").order_by("id"))
    rows = spots.answers(accepted)
    for su in spots.one_each(accepted):
        if only and spots.person(su) != only:
            continue
        places = [s for s in accepted if spots.person(s) == spots.person(su)]
        mine = [t for t in targets if (attendance(places, rows, t) or ("out",))[0] != "out"]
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
            out["notified"] += 1
        else:
            out["failed"] += 1                                  # kept with every place it is about: it lasts as long as one does
            UnsentNotice.objects.bulk_create([UnsentNotice(boat=boat, signup=s, racing=racing, note=note.strip(), **t.filters)
                                              for t in mine for s in places if covers(s, t)])
    return out


def share_notices(su: CrewSignup) -> None:
    """Someone owed an email joined the crew another way: keep it with that place as well, in case the first one goes."""
    owed = UnsentNotice.objects.filter(boat=su.boat, signup__email__iexact=su.email.strip()).select_related("race", "event")
    had = {target_of(n).key for n in owed if n.signup_id == su.pk}
    new = {target_of(n).key: n for n in owed if target_of(n).key not in had and covers(su, target_of(n))}
    UnsentNotice.objects.bulk_create([UnsentNotice(boat=su.boat, signup=su, race=n.race, event=n.event, racing=n.racing, note=n.note)
                                      for n in new.values()])


def unsent_notices(boat: Boat) -> dict[tuple, dict[int, Target]]:
    """Emails that did not go and are still true, as {(person, racing, note): {notice id: what it is about}}."""
    waiting = list(UnsentNotice.objects.filter(spots.still_coming(), boat=boat).select_related("signup", "race__series", "event"))
    if not waiting:
        return {}
    accepted = list(CrewSignup.objects.filter(boat=boat, status="accepted"))
    rows, out = spots.answers(accepted), {}
    for n in waiting:
        who, t = spots.person(n.signup), target_of(n)
        here = attendance([s for s in accepted if spots.person(s) == who], rows, t)
        if here and here[0] != "out" and is_sailing(boat, t) == n.racing:
            out.setdefault((who, n.racing, n.note), {})[n.pk] = t
    return out


def retry_notices(boat: Boat) -> dict:
    """Send those again, and nobody else's. Each is taken off the list just before it is sent, so pressing twice does not
    send twice and stopping half way loses none of the rest; an email that fails again goes back on it."""
    out = {"notified": 0, "failed": 0}
    if not alerts.enabled():                                    # the page says so, and the list stays (skipper_retry_notices)
        return out
    for (who, racing, note), about in unsent_notices(boat).items():
        with transaction.atomic():
            here = UnsentNotice.objects.filter(pk__in=about)
            left = {about[pk].key: about[pk] for pk in here.values_list("pk", flat=True)}
            here.delete()
        done = notify_crew_racing(boat, list(left.values()), racing, note, only=who)
        out = {k: out[k] + done[k] for k in out}
    return out


# ---- links and email --------------------------------------------------------------------------------------------
def rsvp_token(signup_id: int, key: str, boat_id: int | None = None) -> str:
    """Signs a reminder link for one sailor, race and boat. Without the boat: as links were made before, see rsvp_check."""
    msg = f"crew-rsvp:{signup_id}:{key}{f':{boat_id}' if boat_id else ''}".encode()
    return hmac.new(settings.SECRET_KEY.encode(), msg, hashlib.sha256).hexdigest()[:40]


def rsvp_check(su: CrewSignup, key: str, token: str) -> str:
    """"ok", "left" when the link was for a boat they have since left (the same sign-up can be on another boat by now), or
    "" when it is not a link we made. A boat they left cannot take the sign-up back, so the boat says which assignment it
    was. An older link names no boat: it is good only while the sign-up has never moved."""
    def made_for(boat_id):
        return hmac.compare_digest(rsvp_token(su.pk, key, boat_id), token or "")
    if su.boat_id and made_for(su.boat_id):
        return "ok"
    if made_for(None):
        return "left" if su.left_boats or not su.boat_id else "ok"
    return "left" if any(made_for(b) for b in su.left_boats) else ""


def rsvp_link(su: CrewSignup, t: Target) -> str:
    return f"{settings.PUBLIC_URL}/crew/rsvp?s={su.pk}&r={t.key}&t={rsvp_token(su.pk, t.key, su.boat_id)}"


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


def place_filled(su: CrewSignup, t: Target, released: bool, asked_through: list[CrewPosting]) -> bool:
    """Whether someone who was out has since been replaced, so that having them back is one more than the boat takes. Call
    it in the transaction that saves the answer. False when the skipper never said how many.

    With a crew size, that is the number. Without one, openings are: the one that offered their place (`released`), the
    one they were accepted through, or else those open for this race."""
    boat, (rid, eid) = su.boat, t.ids
    postings = list(CrewPosting.objects.filter(boat=boat, removed=False, **t.filters))
    taken = spots.filled(postings)

    def left(ps):
        return sum(max(0, p.spots - taken[p.id]) for p in ps)
    own = [p for p in postings if p in asked_through]
    if crew_size(boat):
        accepted = list(CrewSignup.objects.filter(boat=boat, status="accepted"))
        single, regular = spots.aboard(accepted, rid, eid, t.obj.series_id if rid else None, spots.outs_of(accepted))
        return max(size_for(boat, t) - 1 - len(single) - len(regular), left(own)) <= 0
    if released:
        post = _auto_posting(boat, t)
        if post is not None and post.removed:                   # deleted since: whoever came through it still has the place
            return post.signups.filter(status="accepted").exclude(race_statuses__status="out").count() >= post.spots
        return post is not None and left([post]) <= 0
    offered = own or [p for p in postings if p.is_open]
    return bool(offered) and left(offered) <= 0


def take_back_spot(su: CrewSignup, t: Target) -> list[CrewSignup]:
    """The sailor can sail after all: remove the spot we opened, which nobody has taken (place_filled). Returns whose
    requests that closed, for tell_opening_gone once the change is saved."""
    if crew_size(su.boat):
        return []
    with transaction.atomic():
        post = _auto_posting(su.boat, t)
        if post is None or post.removed or post.spots < 1:
            return []
        told = []
        if post.spots == 1 and not post.signups.exists():
            post.delete()
        else:
            post.spots -= 1
            if post.spots == 0:
                post.is_open = False
                told = close_requests(post)
            post.save(update_fields=["spots", "is_open"])
    return told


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


def remove_opening(post: CrewPosting) -> list[CrewSignup]:
    """Delete an opening as far as anyone can see. The row stays, so accepted crew keep their place, race and role. Returns
    whose requests that closed, for tell_opening_gone once the change is saved."""
    with transaction.atomic():
        hold(post.boat)
        post.is_open, post.closed_by_skipper, post.removed = False, True, True
        post.save(update_fields=["is_open", "closed_by_skipper", "removed"])
        waiting = close_requests(post)
        sync_openings(post.boat)
    return waiting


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


class PlaceFilled(Exception):
    """Someone who was out would sail after all, but their place has gone to someone else. They are still out."""


def answer(su: CrewSignup, t: Target, status: str, source: str, over: bool = False) -> bool:
    """Record in/out. A regular sailor's "out" from the sailor or the deadline opens a spot; a later "in" takes it back.
    Someone on the regular crew twice (for the season and for a series) gives one answer for both. A deadline counts only
    if the question is still open when it is recorded: False if it was not, and then nothing changes.

    Coming back after being out needs a place. When it has been filled this raises PlaceFilled, and only the skipper can
    take them as one more (`over`); the skipper is told once that they would like to."""
    text, gone, refused = "", [], False
    with transaction.atomic():
        places = regular_places(su, t) if is_regular(su) else list(CrewSignup.objects.filter(pk=su.pk, boat=su.boat, status="accepted"))
        if not any(s.pk == su.pk for s in places):               # they left this boat a moment ago
            return False
        row = spots.answers(places).get((su.pk, *t.ids))
        own = list(own_places(su, t).select_related("posting")) if is_regular(su) else []
        if source == "timeout" and (row is None or row.status != "waiting" or pulled_out(su.boat, t) or own):
            return False
        was, released = (row.status, row.released) if row else ("in", False)
        filled = status == "in" and status_of(su, t) == "out" and place_filled(su, t, released, [s.posting for s in [su, *own] if s.posting])
        refused = filled and not over
        if status == "out" and source in ("crew", "timeout") and is_regular(su):
            # their no covers a request for this race alone as well; its opening, if it had one, has the place back
            coming = status_of(su, t) != "out"
            back = [s.posting for s in own if s.posting and not s.posting.removed]
            own_places(su, t).update(status=CrewSignup.Status.WITHDRAWN)
            opened = was == "out" and released
            if was != "out" and not released:                   # their regular place opens once, however often they say no
                released = opened = not back and release_spot(su, t)
            if coming:
                text = (f"{su.name} cannot sail {_when(t)}{' (no answer to the reminder)' if source == 'timeout' else ''}."
                        + (" A spot has been opened for other crew." if opened or any(p.is_open for p in back) else ""))
        elif refused:
            if source == "crew" and (row is None or row.source != "wants"):
                status, source = "out", "wants"
                text = (f"{su.name} can sail {_when(t)} after all, but their place has been filled, so they are still marked out. "
                        "To take them as well, choose Mark in beside their name on the roster.")
                places += own
            else:
                places = []                                     # the skipper knows already, or is being asked now
        else:
            if status == "in" and released and not own and not filled:
                gone, released = take_back_spot(su, t), False
                text = f"{su.name} can sail {_when(t)} after all. The opened spot was removed if nobody had taken it."
            places += own                                       # one answer, wherever it is looked up
        for place in places:
            CrewRaceStatus.objects.update_or_create(signup=place, **t.filters, defaults={"status": status, "source": source, "released": released})
        sync_openings(su.boat)
    tell_opening_gone(gone)
    if text:
        tell_skipper(su, t, text)
    if refused:
        raise PlaceFilled
    return True


def _remind(places: list[CrewSignup], t: Target, days: int) -> str:
    """The next step for one person and one race, if it is due: "asked", "nudged", "released" or ""."""
    su = places[0]
    row = spots.answers(places).get((su.pk, *t.ids))
    if own_places(su, t).exists() or pulled_out(su.boat, t):
        return ""
    if row is None:
        if days > DEADLINE_DAYS and ask_crew(su, t):
            with transaction.atomic():
                now = regular_places(su, t)                      # they may have left, or been marked in or out, while it was sent
                asked = CrewRaceStatus(status="waiting", source="asked", asked_at=timezone.now())
                for place in now if not any(key[1:] == t.ids for key in spots.answers(now)) else []:
                    _write(place, t, asked)
            return "asked"
    elif row.status == "waiting" and days <= DEADLINE_DAYS:
        return "released" if answer(su, t, "out", "timeout") else ""
    elif row.status == "waiting" and days <= NUDGE_DAYS and row.nudged_at is None and ask_crew(su, t, nudge=True):
        CrewRaceStatus.objects.filter(signup__in=places, **t.filters).update(nudged_at=timezone.now())
        return "nudged"
    return ""


def run_reminders(today: date | None = None) -> dict:
    """The scheduled job. Safe to run as often as you like: every step happens once per person, boat and race."""
    today = today or date.today()
    counts = {"asked": 0, "nudged": 0, "released": 0}
    for boat in Boat.objects.filter(crew_signups__status="accepted").distinct():
        hold(boat)
    for boat in Boat.objects.filter(crew_info__crew_size__isnull=False).distinct():
        sync_openings(boat)                                      # posts spots as races come within the window
    if not alerts.enabled():
        return counts
    regulars = CrewSignup.objects.filter(status="accepted", race=None, event=None, boat__isnull=False).select_related("boat")
    by_boat: dict[int, list[Target]] = {}
    for su in spots.one_each_per_boat(regulars):
        for t in by_boat.setdefault(su.boat_id, targets_for(su.boat)):
            days = (t.date - today).days
            places = regular_places(su, t) if days <= ASK_DAYS else []       # read again each time: the job can take a while
            step = _remind(places, t, days) if places else ""
            if step:
                counts[step] += 1
    log.info("crew reminders: %s", counts)
    return counts
