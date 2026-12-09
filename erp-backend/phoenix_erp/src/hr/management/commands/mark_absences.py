"""
Mark working days with no clock-in as absent (or on leave), by hand.

The nightly task hr.tasks.mark_absences does this automatically for the last
week. Use this to preview it or to fill in a specific day or range:

    python manage.py mark_absences --dry-run              # last 7 days, preview
    python manage.py mark_absences --date 2026-12-10
    python manage.py mark_absences --from 2026-12-09 --to 2026-12-12 --dry-run

Only adds missing records; never changes an existing one.
"""
from datetime import date, timedelta

from django.core.management.base import BaseCommand, CommandError

from hr.services.absence_marking import CATCH_UP_DAYS, mark_absences, mark_recent_absences


class Command(BaseCommand):
    help = 'Mark working days with no clock-in as absent (approved leave as on_leave).'

    def add_arguments(self, parser):
        parser.add_argument('--date', help='One day, YYYY-MM-DD.')
        parser.add_argument('--from', dest='date_from', help='First day of a range, YYYY-MM-DD.')
        parser.add_argument('--to', dest='date_to', help='Last day of a range, YYYY-MM-DD.')
        parser.add_argument('--dry-run', action='store_true', help='Show counts without saving.')

    def handle(self, *args, **options):
        dry_run = options['dry_run']

        def parse(value, name):
            try:
                return date.fromisoformat(value)
            except (TypeError, ValueError):
                raise CommandError(f'{name} must be YYYY-MM-DD.')

        if options['date']:
            days = [parse(options['date'], '--date')]
        elif options['date_from'] or options['date_to']:
            start = parse(options['date_from'], '--from')
            end = parse(options['date_to'], '--to')
            if end < start:
                raise CommandError('--to is before --from.')
            if (end - start).days > 366:
                raise CommandError('Give at most a year at a time.')
            days = [start + timedelta(days=n) for n in range((end - start).days + 1)]
        else:
            days = None

        results = (
            [mark_absences(day, dry_run=dry_run) for day in days]
            if days is not None
            else mark_recent_absences(days=CATCH_UP_DAYS, dry_run=dry_run)
        )

        total = {'absent': 0, 'on_leave': 0}
        for item in results:
            if item.get('skipped'):
                self.stdout.write(f"{item['date']}: skipped ({item['skipped'].replace('_', ' ')})")
                continue
            counts = ', '.join(
                f'{key.replace("_", " ")} {value}'
                for key, value in item.items()
                if key not in ('date', 'dry_run')
            )
            self.stdout.write(f"{item['date']}: {counts or 'nothing to do'}")
            total['absent'] += item.get('absent', 0)
            total['on_leave'] += item.get('on_leave', 0)

        verb = 'Would mark' if dry_run else 'Marked'
        self.stdout.write(self.style.SUCCESS(
            f"{verb} {total['absent']} absent and {total['on_leave']} on leave."
        ))
