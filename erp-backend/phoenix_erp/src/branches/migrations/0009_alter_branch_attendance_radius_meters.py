from django.db import migrations, models
import django.core.validators


class Migration(migrations.Migration):

    dependencies = [
        ("branches", "0008_location_capture_until_closed"),
    ]

    operations = [
        migrations.AlterField(
            model_name="branch",
            name="attendance_radius_meters",
            field=models.PositiveIntegerField(
                default=50,
                help_text="Office building geofence radius in meters. Clock-in may allow additional room for reported GPS accuracy. Ignored if latitude/longitude aren't set.",
                validators=[
                    django.core.validators.MinValueValidator(10),
                    django.core.validators.MaxValueValidator(50000),
                ],
            ),
        ),
    ]
