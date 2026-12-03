"""
LoanFeeApplication rows were saved without a tenant when no request tenant
was set. The tenant-scoped default manager hid them, so already-posted fees
were listed as "not collected" and collecting them failed on the unique
(loan_account, fee_config) constraint. Copy the tenant from the loan.
"""
from django.db import migrations
from django.db.models import OuterRef, Subquery


def backfill(apps, schema_editor):
    LoanFeeApplication = apps.get_model('loans', 'LoanFeeApplication')
    LoanAccount = apps.get_model('loans', 'LoanAccount')
    LoanFeeApplication._base_manager.filter(tenant__isnull=True).update(
        tenant_id=Subquery(
            LoanAccount._base_manager.filter(pk=OuterRef('loan_account_id')).values('tenant_id')[:1]
        )
    )


class Migration(migrations.Migration):

    dependencies = [
        ('loans', '0032_restructure_is_correction'),
    ]

    operations = [
        migrations.RunPython(backfill, migrations.RunPython.noop),
    ]
