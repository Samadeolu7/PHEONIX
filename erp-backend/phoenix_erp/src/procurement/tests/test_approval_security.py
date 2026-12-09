"""Purchase-order status/approval hardening (serializer + approve/acknowledge)."""
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase

from procurement.serializers import (
    PurchaseOrderDetailSerializer,
    PurchaseOrderItemSerializer,
    PurchaseOrderSerializer,
)
from procurement.views import PurchaseOrderViewSet


class PurchaseOrderSerializerTests(SimpleTestCase):
    def test_status_cannot_be_set_to_approved_or_later(self):
        for bad in ('approved', 'sent', 'acknowledged', 'received', 'cancelled'):
            ser = PurchaseOrderSerializer(data={'status': bad}, partial=True)
            self.assertFalse(ser.is_valid(), bad)
            self.assertIn('status', ser.errors, bad)

    def test_status_draft_and_submitted_are_allowed(self):
        for ok in ('draft', 'submitted'):
            ser = PurchaseOrderSerializer(data={'status': ok}, partial=True)
            self.assertTrue(ser.is_valid(), ser.errors)
            self.assertEqual(ser.validated_data['status'], ok)

    def test_editing_non_editable_po_is_rejected(self):
        for st in ('approved', 'sent', 'acknowledged', 'received', 'cancelled'):
            instance = SimpleNamespace(status=st)
            ser = PurchaseOrderSerializer(instance, data={'notes': 'x'}, partial=True)
            self.assertFalse(ser.is_valid(), st)
            self.assertIn('can no longer be edited', str(ser.errors), st)

    def test_editing_draft_or_submitted_po_is_allowed(self):
        for st in ('draft', 'submitted'):
            instance = SimpleNamespace(status=st)
            ser = PurchaseOrderSerializer(instance, data={'notes': 'x'}, partial=True)
            self.assertTrue(ser.is_valid(), ser.errors)

    def test_server_controlled_po_fields_are_read_only(self):
        fields = PurchaseOrderSerializer().fields
        for name in ('total_amount', 'subtotal', 'requires_approval', 'approved_by',
                     'approved_at', 'acknowledged_at'):
            self.assertTrue(fields[name].read_only, name)

    def test_item_total_price_and_quantity_received_are_read_only(self):
        fields = PurchaseOrderItemSerializer().fields
        self.assertTrue(fields['total_price'].read_only)
        self.assertTrue(fields['quantity_received'].read_only)
        nested = PurchaseOrderDetailSerializer().fields['items'].child.fields
        self.assertTrue(nested['total_price'].read_only)
        self.assertTrue(nested['quantity_received'].read_only)


def _view(po, user, data=None):
    view = PurchaseOrderViewSet()
    view.request = SimpleNamespace(user=user, data=data or {})
    view.format_kwarg = None
    view.get_object = lambda: po
    view.get_serializer = lambda instance=None, *a, **kw: SimpleNamespace(data={'id': 1})
    return view


class PurchaseOrderActionTests(SimpleTestCase):
    def _effective(self, limit=None):
        return SimpleNamespace(can_approve=True, approval_limit=limit)

    def test_creator_cannot_approve_own_po(self):
        user = SimpleNamespace(pk=5, username='maker')
        po = mock.MagicMock(status='submitted', created_by_id=5, owner_id=99,
                            total_amount=Decimal('100'))
        view = _view(po, user)
        with mock.patch('permissions.services.PermissionResolver.resolve',
                        return_value=self._effective()):
            resp = view.approve(view.request, pk=1)
        self.assertEqual(resp.status_code, 403)
        self.assertIn('raised', resp.data['detail'])
        po.save.assert_not_called()
        self.assertEqual(po.status, 'submitted')

    def test_other_user_can_approve_submitted_po(self):
        user = SimpleNamespace(pk=6, username='checker', get_full_name=lambda: 'C', branch=None)
        po = mock.MagicMock(status='submitted', created_by_id=5, owner_id=99,
                            total_amount=Decimal('100'))
        view = _view(po, user)
        with mock.patch('permissions.services.PermissionResolver.resolve',
                        return_value=self._effective(Decimal('1000'))), \
                mock.patch('notifications.services.NotificationService'):
            resp = view.approve(view.request, pk=1)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(po.status, 'approved')
        self.assertEqual(po.approved_by, user)
        po.save.assert_called_once()

    def test_approve_over_limit_is_403(self):
        user = SimpleNamespace(pk=6, username='checker')
        po = mock.MagicMock(status='submitted', created_by_id=5, owner_id=99,
                            total_amount=Decimal('5000'))
        view = _view(po, user)
        with mock.patch('permissions.services.PermissionResolver.resolve',
                        return_value=self._effective(Decimal('1000'))):
            resp = view.approve(view.request, pk=1)
        self.assertEqual(resp.status_code, 403)
        po.save.assert_not_called()

    def test_approve_fails_closed_when_permission_check_errors(self):
        user = SimpleNamespace(pk=6, username='checker')
        po = mock.MagicMock(status='submitted', created_by_id=5, owner_id=99)
        view = _view(po, user)
        with mock.patch('permissions.services.PermissionResolver.resolve',
                        side_effect=RuntimeError('boom')):
            resp = view.approve(view.request, pk=1)
        self.assertEqual(resp.status_code, 403)
        po.save.assert_not_called()

    def test_acknowledge_requires_sent_status(self):
        user = SimpleNamespace(pk=6)
        for st in ('draft', 'submitted', 'approved', 'acknowledged', 'received', 'cancelled'):
            po = mock.MagicMock(status=st)
            view = _view(po, user)
            resp = view.acknowledge(view.request, pk=1)
            self.assertEqual(resp.status_code, 400, st)
            po.save.assert_not_called()

    def test_acknowledge_sent_po_succeeds(self):
        user = SimpleNamespace(pk=6)
        po = mock.MagicMock(status='sent')
        view = _view(po, user, data={'supplier_po_number': 'SUP-1'})
        resp = view.acknowledge(view.request, pk=1)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(po.status, 'acknowledged')
        self.assertEqual(po.supplier_po_number, 'SUP-1')
        po.save.assert_called_once()
