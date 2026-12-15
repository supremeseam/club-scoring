"""Crew alerts: email sailors who asked to hear when a boat needs crew for a race.

Rules that keep this safe:
  * an address gets nothing until its owner clicks the link in a confirmation email;
  * every email carries a one-click unsubscribe link;
  * a sailor already signed up for the race (on any boat) is not emailed about it;
  * one email per sailor per posting, however often the posting is edited;
  * the email never contains the skipper's or any sailor's contact details, only a link to the crew board;
  * with CREW_MAIL_FROM unset nothing is sent at all.
"""
import hashlib
import hmac
import logging
import threading

from django.conf import settings
from django.db import IntegrityError

from .models import CrewAlert, CrewAlertSent, CrewPosting, CrewSignup

log = logging.getLogger(__name__)
MAX_PER_POSTING = 300


def enabled() -> bool:
    return bool(settings.CREW_MAIL_FROM)


def token_for(purpose: str, email: str) -> str:
    """A link token for this address and purpose. Not guessable without the server's SECRET_KEY."""
    msg = f"crew-alert:{purpose}:{email.strip().lower()}".encode()
    return hmac.new(settings.SECRET_KEY.encode(), msg, hashlib.sha256).hexdigest()[:40]


def token_ok(purpose: str, email: str, token: str) -> bool:
    return hmac.compare_digest(token_for(purpose, email), token or "")


def _link(purpose: str, email: str) -> str:
    from urllib.parse import quote
    return f"{settings.PUBLIC_URL}/crew/alerts?{purpose}={quote(email.lower())}&t={token_for(purpose, email)}"


def send_mail(to: str, subject: str, body: str) -> bool:
    """Send one plain-text email through Amazon SES. Returns False (and logs) instead of raising."""
    if not enabled():
        return False
    try:
        import boto3
        ses = boto3.client("sesv2", region_name=settings.CREW_MAIL_REGION)
        kwargs = {"FromEmailAddress": settings.CREW_MAIL_FROM, "Destination": {"ToAddresses": [to]},
                  "Content": {"Simple": {"Subject": {"Data": subject, "Charset": "UTF-8"},
                                         "Body": {"Text": {"Data": body, "Charset": "UTF-8"}}}}}
        if settings.CREW_MAIL_REPLY_TO:
            kwargs["ReplyToAddresses"] = [settings.CREW_MAIL_REPLY_TO]
        ses.send_email(**kwargs)
        return True
    except Exception:                                       # a mail problem must never break the crew board
        log.exception("crew alert email could not be sent")
        return False


def send_confirmation(alert: CrewAlert) -> bool:
    body = (
        f"Hello {alert.name or 'sailor'},\n\n"
        "Someone asked for crew-opening alerts to be sent to this address. If that was you, confirm here:\n\n"
        f"{_link('confirm', alert.email)}\n\n"
        "Then you will get an email when a boat posts that it needs crew for a race you have not already "
        "signed up for. If it was not you, ignore this message and nothing will be sent.\n")
    return send_mail(alert.email, "Confirm crew alerts", body)


def _race_text(p: CrewPosting) -> str:
    if p.event_id:
        e = p.event
        return f"{e.club + ': ' if e.club else ''}{e.title}, {e.date:%A %B %d}"
    r = p.race
    return f"{r.series.name}, race {r.number}, {r.date:%A %B %d}"


def _body(alert: CrewAlert, p: CrewPosting) -> str:
    lines = [f"Hello {alert.name or 'sailor'},", "",
             f"{p.boat.name} needs crew for {_race_text(p)}."]
    if p.role:
        lines.append(f"Position: {p.role} ({p.spots} spot{'s' if p.spots != 1 else ''})")
    if p.experience:
        lines.append(f"Experience wanted: {p.experience}")
    if p.notes:
        lines.append(f"Note from the skipper: {p.notes}")
    lines += ["", f"See the crew board and offer to crew: {settings.PUBLIC_URL}/crew", "",
              "You are getting this because you asked for crew-opening alerts. Stop them any time:",
              _link("unsubscribe", alert.email), ""]
    return "\n".join(lines)


def recipients_for(p: CrewPosting):
    """Confirmed, active alert subscribers not already signed up for this posting's race and not yet emailed."""
    if (p.race_id is None and p.event_id is None) or not p.is_open:
        return []
    target = {"race_id": p.race_id} if p.race_id else {"event_id": p.event_id}
    taken = {e.lower() for e in CrewSignup.objects.filter(**target)
             .exclude(status__in=[CrewSignup.Status.WITHDRAWN, CrewSignup.Status.DECLINED])
             .values_list("email", flat=True)}
    already = set(CrewAlertSent.objects.filter(posting=p).values_list("alert_id", flat=True))
    return [a for a in CrewAlert.objects.filter(confirmed=True, active=True).order_by("id")
            if a.email.lower() not in taken and a.id not in already][:MAX_PER_POSTING]


def notify_posting(posting_id: int) -> int:
    """Email everyone who should hear about this posting. Returns how many were sent."""
    if not enabled():
        return 0
    p = CrewPosting.objects.select_related("boat", "race", "race__series", "event").filter(pk=posting_id).first()
    if p is None:
        return 0
    sent = 0
    for alert in recipients_for(p):
        try:
            CrewAlertSent.objects.create(alert=alert, posting=p)       # claim it first: a repeat run skips this one
        except IntegrityError:
            continue
        if send_mail(alert.email, f"{p.boat.name} needs crew: {_race_text(p)}", _body(alert, p)):
            sent += 1
        else:
            CrewAlertSent.objects.filter(alert=alert, posting=p).delete()
    log.info("crew alerts sent for posting %s: %s", p.pk, sent)
    return sent


def notify_postings(posting_ids: list[int]) -> int:
    """One email per sailor for a batch of openings (for example every race of a series), listing each race they have
    not already signed up for. Same rules as a single posting: confirmed and active sailors only, one email per posting."""
    if not enabled():
        return 0
    posts = list(CrewPosting.objects.select_related("boat", "race", "race__series", "event")
                 .filter(pk__in=posting_ids, is_open=True).order_by("race__date", "event__date", "id"))
    posts = [p for p in posts if p.race_id or p.event_id]
    if len(posts) == 1:
        return notify_posting(posts[0].pk)
    sent = 0
    by_alert: dict[int, tuple[CrewAlert, list[CrewPosting]]] = {}
    for p in posts:
        for a in recipients_for(p):
            by_alert.setdefault(a.id, (a, []))[1].append(p)
    for alert, mine in by_alert.values():
        made = []
        for p in mine:
            try:
                CrewAlertSent.objects.create(alert=alert, posting=p)
                made.append(p)
            except IntegrityError:
                continue
        if not made:
            continue
        boat = made[0].boat
        lines = "\n".join(f"  - {_race_text(p)}" + (f" ({p.role})" if p.role else "") for p in made)
        body = (f"Hello {alert.name or 'sailor'},\n\n{boat.name} needs crew for {len(made)} races:\n{lines}\n\n"
                f"See the crew board and offer to crew: {settings.PUBLIC_URL}/crew\n\n"
                "You are getting this because you asked for crew-opening alerts. Stop them any time:\n"
                f"{_link('unsubscribe', alert.email)}\n")
        if send_mail(alert.email, f"{boat.name} needs crew for {len(made)} races", body):
            sent += 1
        else:
            CrewAlertSent.objects.filter(alert=alert, posting__in=made).delete()
    return sent


def notify_postings_later(postings: list) -> None:
    if not enabled() or not postings:
        return
    from django.db import transaction
    ids = [p.pk for p in postings]
    transaction.on_commit(lambda: threading.Thread(target=notify_postings, args=(ids,), daemon=True).start())


def notify_posting_later(posting: CrewPosting) -> None:
    """Send in the background after the request is saved, so a slow mail service never slows the skipper down."""
    if not enabled() or (posting.race_id is None and posting.event_id is None) or not posting.is_open:
        return
    from django.db import transaction
    pk = posting.pk
    transaction.on_commit(lambda: threading.Thread(target=notify_posting, args=(pk,), daemon=True).start())
