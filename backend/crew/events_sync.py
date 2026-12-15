"""Bring other clubs' races and regattas into the crew board from the club website's public schedule.

Reads CLUB_WEBSITE + /schedule.json (date, club, title, ours). Events the club hosts itself ("ours") are skipped: those
are scored races here. Safe to run repeatedly; an event that disappears from the schedule is switched off, never
deleted, so boats' entries and openings are not lost if a date is only moved."""
import json
import logging
import urllib.request
from datetime import date

from django.conf import settings
from django.utils import timezone

from .models import OutsideEvent

log = logging.getLogger(__name__)


def _fetch() -> list[dict]:
    base = (settings.CLUB_WEBSITE or "").rstrip("/")
    if not base.startswith("https://"):
        raise ValueError("CLUB_WEBSITE is not set to an https address")
    req = urllib.request.Request(f"{base}/schedule.json", headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=5) as resp:                       # noqa: S310 (https checked above)
        data = json.loads(resp.read(1_000_000))
    return data["races"] if isinstance(data, dict) and isinstance(data.get("races"), list) else []


def import_schedule(rows: list[dict] | None = None) -> dict:
    try:
        rows = _fetch() if rows is None else rows
    except Exception as exc:                                                    # never break the caller
        log.info("event=schedule_import_failed reason=%s", type(exc).__name__)
        return {"added": 0, "updated": 0, "switched_off": 0, "error": "Could not read the club website's schedule"}
    today = date.today()
    seen, added, updated = set(), 0, 0
    for r in rows:
        try:
            when = date.fromisoformat(str(r.get("date", ""))[:10])
        except ValueError:
            continue
        title, club = str(r.get("title", "")).strip()[:200], str(r.get("club", "")).strip()[:20]
        if r.get("ours") is True or not title or when < today:
            continue
        key = f"{when.isoformat()}|{club}|{title}"[:300]
        seen.add(key)
        obj, created = OutsideEvent.objects.get_or_create(source_key=key, defaults={
            "date": when, "club": club, "title": title})
        if created:
            added += 1
        elif not obj.active:
            obj.active = True
            obj.save(update_fields=["active"])
            updated += 1
    off = OutsideEvent.objects.filter(date__gte=today, active=True).exclude(source_key__in=seen)
    switched = off.update(active=False)
    return {"added": added, "updated": updated, "switched_off": switched}
