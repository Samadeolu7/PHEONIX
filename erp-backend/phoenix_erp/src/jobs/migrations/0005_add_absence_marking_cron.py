# Generated manually
#
# Registers the nightly absence marking (no clock-in on a working day ->
# "absent") as an explicit PeriodicTask row (see 0001_ensure_periodic_tasks.py
# for why CELERY_BEAT_SCHEDULE alone isn't relied on here).
# 23:30 UTC = 00:30 WAT, just after the day it marks has ended.

from django.db import migrations

SCHEDULE = [
    ('mark-absences', 'hr.tasks.mark_absences',
     '30', '23', '*', '*', '*'),
]


def ensure_periodic_tasks(apps, schema_editor):
    CrontabSchedule = apps.get_model('django_celery_beat', 'CrontabSchedule')
    PeriodicTask = apps.get_model('django_celery_beat', 'PeriodicTask')

    for name, task, minute, hour, day_of_month, month_of_year, day_of_week in SCHEDULE:
        schedule, _ = CrontabSchedule.objects.get_or_create(
            minute=minute, hour=hour,
            day_of_month=day_of_month, month_of_year=month_of_year, day_of_week=day_of_week,
            defaults={'timezone': 'UTC'},
        )
        PeriodicTask.objects.update_or_create(
            name=name,
            defaults={'task': task, 'crontab': schedule, 'enabled': True},
        )


def remove_periodic_tasks(apps, schema_editor):
    PeriodicTask = apps.get_model('django_celery_beat', 'PeriodicTask')
    PeriodicTask.objects.filter(name__in=[name for name, *_ in SCHEDULE]).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('jobs', '0004_add_prepaid_amortization_cron'),
    ]

    operations = [
        migrations.RunPython(ensure_periodic_tasks, remove_periodic_tasks),
    ]
