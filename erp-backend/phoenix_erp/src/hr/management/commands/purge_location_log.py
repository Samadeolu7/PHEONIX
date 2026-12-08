"""Condense staff location log days older than LOCATION_LOG_RETENTION_DAYS (also runs nightly)."""
from django.core.management.base import BaseCommand

from hr.services.location_tracking import purge_old_location_log, retention_days


class Command(BaseCommand):
    help = (
        'Write one summary per staff member per day for location-log days older than '
        'LOCATION_LOG_RETENTION_DAYS, then delete those days\' readings and app events.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Only report what would happen.')

    def handle(self, *args, dry_run=False, **options):
        stats = purge_old_location_log(dry_run=dry_run)
        verb = 'Would summarise' if dry_run else 'Summarised'
        self.stdout.write(
            f"{verb} {stats['days']} day(s) before {stats['cutoff']} "
            f"(keeping {retention_days()} days): {stats['summaries']} summaries, "
            f"{stats['readings']} readings and {stats['events']} events "
            f"{'to delete' if dry_run else 'deleted'}."
        )
