"""Who takes which spot. Every count of places filled, places left and "is there room?" comes from here, so the public
board, the skipper's screens, the emails and the accept button all agree.

One person takes one place on a boat for a race, however many requests they made: a request for that race counts before
their place on the regular crew. People are matched by email address.
"""
from datetime import date

from django.db.models import Exists, OuterRef, Q

from racing.models import Race, Series

from .models import (BoatCrewInfo, BoatEvent, BoatRaceChoice, CrewPosting, CrewRaceStatus, CrewSignup,
                     CrewTargetSize)


def person(su: CrewSignup) -> str:
    return su.email.strip().lower()


def _when(su: CrewSignup):
    return (su.accepted_at or su.created_at, su.id)


def one_each(signups) -> list[CrewSignup]:
    """The earliest sign-up of each person."""
    seen, out = set(), []
    for su in sorted(signups, key=_when):
        if person(su) not in seen:
            seen.add(person(su))
            out.append(su)
    return out


def one_each_per_boat(signups) -> list[CrewSignup]:
    boats: dict[int, list[CrewSignup]] = {}
    for su in signups:
        boats.setdefault(su.boat_id, []).append(su)
    return [su for mine in boats.values() for su in one_each(mine)]


def still_coming(prefix: str = "", today: date | None = None) -> Q:
    """Rows with no race or event, or one that has not been sailed or called off."""
    today = today or date.today()
    return ((Q(**{f"{prefix}race__isnull": True}) | Q(**{f"{prefix}race__status": Race.Status.SCHEDULED, f"{prefix}race__date__gte": today}))
            & (Q(**{f"{prefix}event__isnull": True}) | Q(**{f"{prefix}event__active": True, f"{prefix}event__date__gte": today})))


def series_live(today: date | None = None) -> Q:
    """Sign-ups for a whole series only while it has a race left to sail, or has no dates yet. A new date brings them back."""
    races = Race.objects.filter(series=OuterRef("series"))
    return (Q(series__isnull=True) | Q(Exists(races.filter(status=Race.Status.SCHEDULED, date__gte=today or date.today())))
            | (~Q(series__status=Series.Status.COMPLETE) & ~Q(Exists(races))))


def live_signups(today: date | None = None) -> Q:
    """Sign-ups for something that can still be sailed: what a skipper is shown and can answer."""
    return still_coming(today=today) & series_live(today)


def live_openings(today: date | None = None):
    """Openings a sailor could answer now, full ones included: open, for an active boat that is sailing it, and not in
    the past."""
    return (CrewPosting.objects.filter(still_coming(today=today), is_open=True, removed=False, boat__active=True)
            .exclude(race__series__status=Series.Status.DRAFT)
            .exclude(Exists(BoatRaceChoice.objects.filter(boat=OuterRef("boat"), race=OuterRef("race"), racing=False)))
            .exclude(Exists(BoatEvent.objects.filter(boat=OuterRef("boat"), event=OuterRef("event"), entered=False)))
            .select_related("boat", "boat__default_fleet", "race", "race__series", "event"))


def said_no(accepted, race_id, event_id, outs) -> set[str]:
    """Crew who are out of this race or event. A regular's no holds however many times they joined the crew."""
    return {person(s) for s in accepted if (s.id, race_id, event_id) in outs}


def aboard(accepted, race_id, event_id, series_id, outs=frozenset()) -> tuple[list[CrewSignup], list[CrewSignup]]:
    """(crew for this race or event only, regular crew) from one boat's accepted sailors, without those who are out. Being
    accepted for the race by itself speaks for someone who is regular crew as well (see season.attendance)."""
    single = one_each(s for s in accepted if (race_id and s.race_id == race_id) or (event_id and s.event_id == event_id))
    not_regular = {person(s) for s in single} | said_no(accepted, race_id, event_id, outs)
    regular = one_each(s for s in accepted if s.race_id is None and s.event_id is None
                       and (s.series_id is None or s.series_id == series_id))
    return [s for s in single if (s.id, race_id, event_id) not in outs], [s for s in regular if person(s) not in not_regular]


def answers(accepted) -> dict[tuple, CrewRaceStatus]:
    """The answer that counts, by (sign-up id, race id, event id). However many ways a person is on a boat's regular crew
    they have one answer for a race: what they or the skipper said, before a missed deadline or a question still open."""
    accepted = list(accepted)
    rows = {(x.signup_id, x.race_id, x.event_id): x for x in CrewRaceStatus.objects.filter(signup__in=accepted)}
    places: dict[tuple, list[CrewSignup]] = {}
    for s in accepted:
        if s.race_id is None and s.event_id is None:
            places.setdefault((s.boat_id, person(s)), []).append(s)
    for mine in places.values():
        for target in {(r, e) for s in mine for (pk, r, e) in rows if pk == s.id} if len(mine) > 1 else ():
            best = max((rows[(s.id, *target)] for s in mine if (s.id, *target) in rows), key=_weight)
            rows.update({(s.id, *target): best for s in mine})
    return rows


def _weight(row: CrewRaceStatus):
    return (row.source in ("crew", "skipper", "wants"), row.source == "timeout", row.updated_at)


def outs_of(accepted) -> set[tuple]:
    return {key for key, row in answers(accepted).items() if row.status == "out"}


def follows_roster(p: CrewPosting) -> bool:
    """An automatic opening whose number of spots still comes from the crew size."""
    return p.auto and not p.own_spots


def set_aside(postings, single) -> int:
    """Places the skipper has spoken for with openings of their own; the automatic opening offers the rest."""
    total = 0
    for p in postings:
        if not follows_roster(p):
            linked = sum(1 for s in single if s.posting_id == p.id)
            total += max(p.spots, linked) if p.is_open or p.closed_by_skipper else linked
    return total


def filled(postings) -> dict[int, int]:
    """Accepted sailors per opening.

    A sign-up counts against its own opening; one made for the boat and race without picking an opening takes a place in
    one opening for that boat and race. A regular crew member who joins AFTER an opening for one race or event was
    posted fills a spot in it, oldest opening first, unless they are out for that race. On a boat with a crew size the
    automatic opening already shrinks when that happens, so they only fill others once that is used up."""
    postings = list(postings)
    if not postings:
        return {}
    boats = {p.boat_id for p in postings}
    wanted = {(p.boat_id, p.race_id, p.event_id) for p in postings}
    groups: dict[tuple, list[CrewPosting]] = {}
    for p in CrewPosting.objects.filter(boat_id__in=boats, removed=False).select_related("race"):
        groups.setdefault((p.boat_id, p.race_id, p.event_id), []).append(p)
    accepted: dict[int, list[CrewSignup]] = {}
    for s in CrewSignup.objects.filter(status="accepted", boat_id__in=boats):
        accepted.setdefault(s.boat_id, []).append(s)
    outs = outs_of([s for group in accepted.values() for s in group])
    sizes = dict(BoatCrewInfo.objects.filter(boat_id__in=boats, crew_size__isnull=False).values_list("boat_id", "crew_size"))
    one_off = {(x.boat_id, x.race_id, x.event_id): x.size for x in CrewTargetSize.objects.filter(boat_id__in=boats)}
    out = {p.id: 0 for p in postings}
    for key in wanted:
        boat_id, race_id, event_id = key
        group, mine = groups.get(key, []), accepted.get(boat_id, [])
        if not group:
            continue
        ids = {p.id for p in group}
        if race_id or event_id:
            single, regular = aboard(mine, race_id, event_id, group[0].race.series_id if race_id else None, outs)
        else:
            general = [s for s in mine if s.race_id is None and s.event_id is None]
            linked = one_each(s for s in general if s.posting_id in ids)
            names = {person(s) for s in linked}
            single, regular = linked + [s for s in one_each(general) if person(s) not in names], []
        for p in group:
            out[p.id] = sum(1 for s in single if s.posting_id == p.id)
        order = sorted(group, key=lambda p: (not p.is_open, not p.auto, p.created_at, p.id))
        if boat_id in sizes:                                # the automatic opening has room for them, even while closed
            loose = [s for s in single if s.posting_id not in ids]
            order.sort(key=lambda p: not (follows_roster(p) and p.spots))
        else:                                               # someone from a deleted opening took that place, not another
            loose = [s for s in single if s.posting_id is None]
        for _ in loose:
            out[next((p for p in order if (p.is_open or follows_roster(p)) and out[p.id] < p.spots), order[0]).id] += 1
        takers = sorted((p for p in group if p.is_open), key=lambda p: (p.created_at, p.id))
        limit = len(regular)
        if boat_id in sizes:
            takers = [p for p in takers if not p.auto]
            spoken_for = set_aside(group, single) + sum(out[p.id] for p in group if follows_roster(p))
            limit = spoken_for - (one_off.get(key, sizes[boat_id]) - 1 - len(regular))
        for s in regular:
            p = next((p for p in takers if p.created_at <= _when(s)[0] and out[p.id] < p.spots), None)
            if p is not None and limit > 0:
                out[p.id] += 1
                limit -= 1
    return out


def room_for(su: CrewSignup, boat) -> int | None:
    """Places left on this boat in the one race or event the sailor asked about. None when the skipper has never said how
    many. For regular crew see season.full_for, which looks at every race they would sail."""
    mine = list(CrewSignup.objects.filter(boat=boat, status="accepted"))
    postings = list(CrewPosting.objects.filter(boat=boat, race_id=su.race_id, event_id=su.event_id, removed=False))
    single, regular = aboard(mine, su.race_id, su.event_id, su.race.series_id if su.race_id else None, outs_of(mine))
    if person(su) in {person(s) for s in regular}:
        return None                                         # already counted as regular crew: no extra place needed
    own = [p for p in postings if p.id == su.posting_id] or [p for p in postings if p.is_open]
    if own:
        count = filled(own)
        return sum(max(0, p.spots - count[p.id]) for p in own)
    info = BoatCrewInfo.objects.filter(boat=boat, crew_size__isnull=False).first()
    if info is None:
        return None
    one_off = CrewTargetSize.objects.filter(boat=boat, race_id=su.race_id, event_id=su.event_id).first()
    return (one_off.size if one_off else info.crew_size) - 1 - len(single) - len(regular)


def matches(su: CrewSignup, p: CrewPosting) -> bool:
    """Whether this opening is one the sailor offered for. An offer never fits a boat they chose to leave; to come back
    they ask that boat themselves."""
    if su.boat_id and su.boat_id != p.boat_id or not su.boat_id and p.boat_id in su.left_boats:
        return False
    if su.race_id:
        return p.race_id == su.race_id
    if su.event_id:
        return p.event_id == su.event_id
    if su.series_id:
        return p.race_id is not None and p.race.series_id == su.series_id
    return True


def openings_for(su: CrewSignup) -> list[CrewPosting]:
    """Openings with a place left that this sailor offered for, soonest first."""
    found = [p for p in live_openings() if matches(su, p)]
    count = filled(found)
    found = [p for p in found if count[p.id] < p.spots]
    return sorted(found, key=lambda p: (p.race.date if p.race_id else p.event.date if p.event_id else date.max, p.id))
