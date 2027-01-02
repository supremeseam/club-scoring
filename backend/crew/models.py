"""Crew board: skippers say where they need crew, sailors offer to crew.

Privacy rule: a sailor's contact details (email, phone, message) are only ever shown to the race committee
and to the skipper of the boat they asked about. The public sees counts and the skipper's own posting text.
"""
import hashlib
import secrets

from django.conf import settings
from django.db import models


class BoatManager(models.Model):
    """Links a skipper login to a boat. Created by the race committee only."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="managed_boats")
    boat = models.ForeignKey("boats.Boat", on_delete=models.CASCADE, related_name="managers")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "boat"], name="uniq_boat_manager")]


class BoatClaim(models.Model):
    """A signed-in member's claim to manage a boat's crew, made from the boat name on their club profile.
    Nothing is linked until the race committee approves it (approval creates the BoatManager link)."""

    class Status(models.TextChoices):
        PENDING = "pending"
        APPROVED = "approved"
        REJECTED = "rejected"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="boat_claims")
    boat = models.ForeignKey("boats.Boat", on_delete=models.CASCADE, related_name="claims")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "boat"], name="uniq_boat_claim")]


class BoatCrewInfo(models.Model):
    """The skipper-editable, crew-related facts about a boat (everything else about a boat is race-committee data)."""
    boat = models.OneToOneField("boats.Boat", on_delete=models.CASCADE, related_name="crew_info")
    notes = models.CharField(max_length=500, blank=True)
    crew_size = models.PositiveSmallIntegerField(null=True, blank=True,
                                                 help_text="People the boat takes racing, the skipper included")
    contact_name = models.CharField(max_length=80, blank=True)
    contact_email = models.EmailField(blank=True)
    contact_phone = models.CharField(max_length=30, blank=True)
    contact_preference = models.CharField(max_length=10, default="app", choices=[
        ("app", "Reply through this site"), ("email", "Email"), ("phone", "Phone / text")])
    updated_at = models.DateTimeField(auto_now=True)


class OutsideEvent(models.Model):
    """A race or regatta hosted by another club, imported from the channel schedule on the club website.
    It is not scored here; it only gives boats and crew something to line up on."""
    date = models.DateField()
    club = models.CharField(max_length=20, blank=True)
    title = models.CharField(max_length=200)
    source_key = models.CharField(max_length=300, unique=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["date", "club", "title"]

    def label(self) -> str:
        return f"{self.club}: {self.title} ({self.date:%b %d})" if self.club else f"{self.title} ({self.date:%b %d})"


class BoatEvent(models.Model):
    """The boat's skipper says it is entering this outside event."""
    boat = models.ForeignKey("boats.Boat", on_delete=models.CASCADE, related_name="entered_events")
    event = models.ForeignKey(OutsideEvent, on_delete=models.CASCADE, related_name="boats")
    entered = models.BooleanField(default=True)            # False: the skipper pulled out, so nothing recruits for it

    class Meta:
        constraints = [models.UniqueConstraint(fields=["boat", "event"], name="one_entry_per_boat_event")]


class CrewPosting(models.Model):
    """An open position. race=None means "any race this season"."""
    boat = models.ForeignKey("boats.Boat", on_delete=models.CASCADE, related_name="crew_postings")
    race = models.ForeignKey("racing.Race", null=True, blank=True, on_delete=models.CASCADE,
                             related_name="crew_postings")
    event = models.ForeignKey("crew.OutsideEvent", null=True, blank=True, on_delete=models.CASCADE,
                              related_name="crew_postings")
    auto = models.BooleanField(default=False, help_text="Opened automatically when regular crew could not sail")
    role = models.CharField(max_length=60, blank=True, help_text="e.g. Trimmer, Bow, Tactician")
    spots = models.PositiveSmallIntegerField(default=1)
    experience = models.CharField(max_length=120, blank=True)
    notes = models.CharField(max_length=500, blank=True)
    is_open = models.BooleanField(default=True)
    # what the skipper decided, which the hourly job must leave alone
    closed_by_skipper = models.BooleanField(default=False)
    own_spots = models.BooleanField(default=False, help_text="The skipper set the number on an automatic opening")
    own_notes = models.BooleanField(default=False, help_text="The skipper wrote the notes on an automatic opening")
    removed = models.BooleanField(default=False, help_text="Deleted by the skipper: kept so its sign-ups are not lost")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["boat__name", "race__date", "id"]


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class CrewSignup(models.Model):
    """A sailor offering to crew: on one posting, on a boat in general, or on any boat for a race."""

    class Status(models.TextChoices):
        PENDING = "pending"
        ACCEPTED = "accepted"
        DECLINED = "declined"
        WITHDRAWN = "withdrawn"

    posting = models.ForeignKey(CrewPosting, null=True, blank=True, on_delete=models.SET_NULL, related_name="signups")
    boat = models.ForeignKey("boats.Boat", null=True, blank=True, on_delete=models.CASCADE, related_name="crew_signups")
    race = models.ForeignKey("racing.Race", null=True, blank=True, on_delete=models.CASCADE, related_name="crew_signups")
    event = models.ForeignKey("crew.OutsideEvent", null=True, blank=True, on_delete=models.CASCADE,
                              related_name="crew_signups")
    # regular crew for one series only (no race or event): they count aboard on that series' races and no others
    series = models.ForeignKey("racing.Series", null=True, blank=True, on_delete=models.CASCADE,
                               related_name="crew_signups")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                             related_name="crew_signups")
    name = models.CharField(max_length=80)
    email = models.EmailField()
    phone = models.CharField(max_length=30, blank=True)
    experience = models.CharField(max_length=200, blank=True)
    message = models.CharField(max_length=500, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    seen_by_skipper = models.BooleanField(default=False)
    wants_opening = models.BooleanField(default=False)              # no skipper could be told: email them about an opening, once
    left_boats = models.JSONField(default=list, blank=True)         # ids of boats they stepped off: this offer is not for those
    skipper_emailed_at = models.DateTimeField(null=True, blank=True)    # when an email about it was accepted for sending
    accepted_at = models.DateTimeField(null=True, blank=True)       # when the skipper said yes
    acknowledged_at = models.DateTimeField(null=True, blank=True)   # when the sailor agreed to the crew-board terms
    token_hash = models.CharField(max_length=64, blank=True)        # lets a no-account sailor check/withdraw
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    @staticmethod
    def new_token() -> str:
        return secrets.token_urlsafe(24)


class SkipperRequest(models.Model):
    """A skipper asking for a login. The race committee approves it (creating the account) or rejects it."""
    name = models.CharField(max_length=80)
    email = models.EmailField()
    boat = models.ForeignKey("boats.Boat", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    boat_text = models.CharField(max_length=120, blank=True)
    message = models.CharField(max_length=300, blank=True)
    status = models.CharField(max_length=10, default="pending",
                              choices=[("pending", "pending"), ("approved", "approved"), ("rejected", "rejected")])
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class PublicAction(models.Model):
    """One row per anonymous write (sign-up, skipper request, registration): the basis for rate limiting.
    Stores a salted hash of the address, never the address itself; old rows are deleted as new ones arrive."""
    kind = models.CharField(max_length=12)
    ip_hash = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["kind", "ip_hash", "created_at"])]


class CrewAlert(models.Model):
    """A sailor who asked to be emailed when a boat posts a crew opening for a race.

    The address only receives alerts after the sailor clicks the link in a confirmation email, so nobody can
    sign someone else up. Confirm and unsubscribe links carry an HMAC of the address (see crew/alerts.py), so no
    secret is stored here."""
    email = models.EmailField(unique=True)
    name = models.CharField(max_length=80, blank=True)
    confirmed = models.BooleanField(default=False)
    active = models.BooleanField(default=True)
    # Everything open arrives in one digest, daily or weekly. Boats in `boats` are followed: their openings are
    # emailed straight away instead, and left out of the digest.
    frequency = models.CharField(max_length=6, default="weekly", choices=[("daily", "Daily"), ("weekly", "Weekly")])
    last_digest_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class CrewAlertBoat(models.Model):
    """A sailor asked to hear straight away when this boat needs crew."""
    alert = models.ForeignKey(CrewAlert, on_delete=models.CASCADE, related_name="boats")
    boat = models.ForeignKey("boats.Boat", on_delete=models.CASCADE, related_name="followers")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["alert", "boat"], name="one_follow_per_alert_boat")]


class CrewAlertSent(models.Model):
    """One alert email per sailor per posting, so editing a posting never emails the same person twice."""
    alert = models.ForeignKey(CrewAlert, on_delete=models.CASCADE, related_name="sent")
    posting = models.ForeignKey(CrewPosting, on_delete=models.CASCADE, related_name="alerts_sent")
    sent_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["alert", "posting"], name="one_alert_per_posting")]


class UnsentNotice(models.Model):
    """A "not racing" or "racing after all" email that could not be sent, one row per sailor and race or event, so the
    skipper can try again for those sailors only. Deleted once sent, or when the boat changes its mind."""
    boat = models.ForeignKey("boats.Boat", on_delete=models.CASCADE, related_name="unsent_notices")
    signup = models.ForeignKey(CrewSignup, on_delete=models.CASCADE, related_name="+")
    race = models.ForeignKey("racing.Race", null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    event = models.ForeignKey(OutsideEvent, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    racing = models.BooleanField()
    note = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(race__isnull=False) ^ models.Q(event__isnull=False),
                                              name="notice_has_one_target")]


class CrewTargetSize(models.Model):
    """One race or event where the boat takes a different number aboard than usual (more crew when it is windy)."""
    boat = models.ForeignKey("boats.Boat", on_delete=models.CASCADE, related_name="size_overrides")
    race = models.ForeignKey("racing.Race", null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    event = models.ForeignKey(OutsideEvent, null=True, blank=True, on_delete=models.CASCADE, related_name="+")
    size = models.PositiveSmallIntegerField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["boat", "race"], condition=models.Q(race__isnull=False), name="one_size_per_boat_race"),
            models.UniqueConstraint(fields=["boat", "event"], condition=models.Q(event__isnull=False), name="one_size_per_boat_event"),
            models.CheckConstraint(condition=models.Q(race__isnull=False) ^ models.Q(event__isnull=False), name="size_has_one_target"),
        ]


class BoatRaceChoice(models.Model):
    """The skipper's own call on whether the boat is racing one race, overriding the default.

    Default: a boat is racing every race of a series the committee entered it in. racing=False is a cancellation
    (crew are told); racing=True adds a race the boat is not entered in."""
    boat = models.ForeignKey("boats.Boat", on_delete=models.CASCADE, related_name="race_choices")
    race = models.ForeignKey("racing.Race", on_delete=models.CASCADE, related_name="boat_choices")
    racing = models.BooleanField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["boat", "race"], name="one_choice_per_boat_race")]


class CrewRaceStatus(models.Model):
    """A regular crew member's answer for one race or outside event.

    No row means "not asked yet", which counts as in. A row is made when the sailor is emailed the week before
    (waiting), and becomes in or out when they answer, or out when the deadline passes with no answer."""

    class Status(models.TextChoices):
        IN = "in"
        OUT = "out"
        WAITING = "waiting"

    class Source(models.TextChoices):
        SKIPPER = "skipper"
        CREW = "crew"
        TIMEOUT = "timeout"
        ASKED = "asked"
        WANTS = "wants"                                    # out, and would sail after all, but the place has been filled

    signup = models.ForeignKey(CrewSignup, on_delete=models.CASCADE, related_name="race_statuses")
    race = models.ForeignKey("racing.Race", null=True, blank=True, on_delete=models.CASCADE,
                             related_name="crew_statuses")
    event = models.ForeignKey(OutsideEvent, null=True, blank=True, on_delete=models.CASCADE,
                              related_name="crew_statuses")
    status = models.CharField(max_length=7, choices=Status.choices, default=Status.IN)
    source = models.CharField(max_length=7, choices=Source.choices, default=Source.SKIPPER)
    asked_at = models.DateTimeField(null=True, blank=True)
    nudged_at = models.DateTimeField(null=True, blank=True)
    released = models.BooleanField(default=False)          # the spot was opened to others
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["signup", "race"], condition=models.Q(race__isnull=False),
                                    name="one_status_per_signup_race"),
            models.UniqueConstraint(fields=["signup", "event"], condition=models.Q(event__isnull=False),
                                    name="one_status_per_signup_event"),
            models.CheckConstraint(condition=models.Q(race__isnull=False) ^ models.Q(event__isnull=False),
                                   name="status_has_one_target"),
        ]
