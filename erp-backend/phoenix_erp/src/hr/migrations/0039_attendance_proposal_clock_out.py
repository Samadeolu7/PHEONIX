from django.db import migrations, models


class Migration(migrations.Migration):
    """Weak-GPS proposals also cover clock-outs (kind), with proposed_time."""

    dependencies = [
        ('hr', '0038_weak_gps_clock_in'),
    ]

    operations = [
        migrations.RemoveConstraint(model_name='weakgpsclockin', name='uniq_weak_gps_clock_in'),
        migrations.RenameField(model_name='weakgpsclockin', old_name='proposed_clock_in', new_name='proposed_time'),
        migrations.AddField(
            model_name='weakgpsclockin', name='kind',
            field=models.CharField(choices=[('clock_in', 'Clock in'), ('clock_out', 'Clock out')],
                                   default='clock_in', max_length=10),
        ),
        migrations.AddField(
            model_name='weakgpsclockin', name='seen_away_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AlterModelOptions(name='weakgpsclockin', options={'ordering': ['-date', 'proposed_time']}),
        migrations.AddConstraint(
            model_name='weakgpsclockin',
            constraint=models.UniqueConstraint(fields=('staff', 'date', 'kind'), name='uniq_attendance_proposal'),
        ),
    ]
