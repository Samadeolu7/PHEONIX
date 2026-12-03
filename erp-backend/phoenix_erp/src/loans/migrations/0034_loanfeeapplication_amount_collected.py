from decimal import Decimal

from django.db import migrations, models
from django.db.models import F


def backfill(apps, schema_editor):
    LoanFeeApplication = apps.get_model('loans', 'LoanFeeApplication')
    LoanFeeApplication._base_manager.filter(posted=True).update(amount_collected=F('calculated_amount'))


class Migration(migrations.Migration):

    dependencies = [
        ('loans', '0033_backfill_loanfeeapplication_tenant'),
    ]

    operations = [
        migrations.AddField(
            model_name='loanfeeapplication',
            name='amount_collected',
            field=models.DecimalField(
                decimal_places=2, default=Decimal('0.00'), max_digits=18,
                help_text=(
                    "How much of the fee has been collected so far. A fee the client's "
                    "savings couldn't cover is collected in parts from later deposits; "
                    "posted becomes True once this reaches calculated_amount."
                ),
            ),
        ),
        migrations.RunPython(backfill, migrations.RunPython.noop),
    ]
