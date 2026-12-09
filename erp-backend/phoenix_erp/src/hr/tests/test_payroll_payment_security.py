"""Payroll / pension remittance double-posting and status-write hardening."""
from datetime import date
from types import SimpleNamespace
from unittest import mock

from django.core.exceptions import ValidationError
from django.test import TestCase

from hr.serializers import PayrollSerializer, PensionRemittanceSerializer
from hr.services.payroll_accounting import PayrollAccountingService


def _payroll_instance(**kw):
    defaults = dict(
        pk=1, status='paid',
        period_start=date(2026, 1, 1), period_end=date(2026, 1, 31),
        pay_date=date(2026, 2, 1),
    )
    defaults.update(kw)
    return SimpleNamespace(**defaults)


class PayrollSerializerTests(TestCase):
    def test_status_field_is_read_only(self):
        self.assertTrue(PayrollSerializer().fields['status'].read_only)

    def test_patch_status_on_paid_payroll_is_ignored(self):
        ser = PayrollSerializer(_payroll_instance(), data={'status': 'approved'}, partial=True)
        self.assertTrue(ser.is_valid(), ser.errors)
        self.assertNotIn('status', ser.validated_data)

    def test_period_cannot_change_once_not_draft(self):
        ser = PayrollSerializer(
            _payroll_instance(status='calculated'),
            data={'pay_date': '2026-03-01'}, partial=True,
        )
        self.assertFalse(ser.is_valid())
        self.assertIn('pay_date', ser.errors)

    def test_unchanged_period_is_allowed_when_not_draft(self):
        ser = PayrollSerializer(
            _payroll_instance(status='calculated'),
            data={'pay_date': '2026-02-01'}, partial=True,
        )
        self.assertTrue(ser.is_valid(), ser.errors)

    def test_period_can_change_while_draft(self):
        ser = PayrollSerializer(
            _payroll_instance(status='draft'),
            data={'pay_date': '2026-03-01'}, partial=True,
        )
        self.assertTrue(ser.is_valid(), ser.errors)


class PensionRemittanceSerializerTests(TestCase):
    LOCKED = ('payrolls', 'payment_account', 'total_employee_pension',
              'total_employer_pension', 'period_start', 'period_end')

    def test_status_is_read_only(self):
        self.assertTrue(PensionRemittanceSerializer().fields['status'].read_only)

    def test_fields_locked_once_not_draft(self):
        for st in ('remitted', 'cancelled'):
            ser = PensionRemittanceSerializer(SimpleNamespace(pk=1, status=st))
            for name in self.LOCKED:
                self.assertTrue(ser.fields[name].read_only, f'{st}:{name}')

    def test_fields_writable_while_draft(self):
        ser = PensionRemittanceSerializer(SimpleNamespace(pk=1, status='draft'))
        self.assertFalse(ser.fields['payrolls'].read_only)
        self.assertFalse(ser.fields['period_start'].read_only)

    def test_payrolls_in_payload_ignored_once_remitted(self):
        ser = PensionRemittanceSerializer(
            SimpleNamespace(pk=1, status='remitted'),
            data={'payrolls': [1, 2], 'period_start': '2026-01-01'}, partial=True,
        )
        self.assertTrue(ser.is_valid(), ser.errors)
        self.assertNotIn('payrolls', ser.validated_data)
        self.assertNotIn('period_start', ser.validated_data)


class PayrollPaymentDoublePostTests(TestCase):
    def test_second_payment_refused_when_journal_entry_already_set(self):
        class FakePayroll:
            objects = mock.MagicMock()

        payroll = FakePayroll()
        payroll.pk = 1
        payroll.status = 'approved'
        payroll.journal_entry_id = 99          # disbursement already posted
        payroll.liabilities_journal_entry = object()
        FakePayroll.objects.select_for_update.return_value.get.return_value = payroll

        with mock.patch('hr.services.payroll_accounting.JournalEntry') as je:
            with self.assertRaises(ValidationError) as ctx:
                PayrollAccountingService(payroll).process_payroll_payment(
                    processed_by=SimpleNamespace(pk=1),
                )
        self.assertIn('already been paid', str(ctx.exception))
        je.objects.create.assert_not_called()

    def test_payment_refused_when_not_approved(self):
        class FakePayroll:
            objects = mock.MagicMock()

        payroll = FakePayroll()
        payroll.pk = 1
        payroll.status = 'paid'
        payroll.journal_entry_id = None
        FakePayroll.objects.select_for_update.return_value.get.return_value = payroll
        with self.assertRaises(ValidationError):
            PayrollAccountingService(payroll).process_payroll_payment(
                processed_by=SimpleNamespace(pk=1),
            )


class PensionRemittanceDoublePostTests(TestCase):
    def _run(self, remittance):
        with mock.patch('hr.models.PensionRemittance.objects') as mgr, \
                mock.patch('hr.services.payroll_accounting.JournalEntry') as je:
            mgr.select_for_update.return_value.get.return_value = remittance
            service = PayrollAccountingService(SimpleNamespace(pk=1))
            with self.assertRaises(ValidationError) as ctx:
                service.create_pension_remittance_entry(
                    remittance, payment_account=object(), remitted_by=SimpleNamespace(pk=1),
                )
            je.objects.create.assert_not_called()
        return str(ctx.exception)

    def test_refused_when_journal_entry_already_posted(self):
        msg = self._run(SimpleNamespace(pk=1, status='draft', journal_entry_id=5))
        self.assertIn('already been remitted', msg)

    def test_refused_when_not_draft(self):
        msg = self._run(SimpleNamespace(pk=1, status='remitted', journal_entry_id=5))
        self.assertIn('Only draft', msg)
