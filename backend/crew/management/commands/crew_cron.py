"""The crew board's scheduled job. Run hourly by the `scheduler` service in compose.yml.

Refreshes other clubs' events once a day, then sends the week-before "can you sail?" emails, the reminders, and opens
spots nobody answered for. Every step is safe to repeat."""
from django.core.management.base import BaseCommand
from django.utils import timezone

from crew import alerts, events_sync, season
from crew.models import OutsideEvent


class Command(BaseCommand):
    help = "Import other clubs' events (daily) and send crew reminders"

    def handle(self, *args, **opts):
        stale = not OutsideEvent.objects.exists() or timezone.now().hour == 3
        if stale:
            self.stdout.write(f"events: {events_sync.import_schedule()}")
        self.stdout.write(f"reminders: {season.run_reminders()}")
        self.stdout.write(f"waiting sailors told: {season.tell_waiting_sailors()}")
        self.stdout.write(f"digests: {alerts.send_digests()}")
