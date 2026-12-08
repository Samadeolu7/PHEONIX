"""Phone / browser notifications (Web Push)."""
import base64
import json
import os
from unittest.mock import MagicMock, patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from branches.models import Branch
from notifications.models import Notification, NotificationChannel, PushSubscription
from users.models import Tenant

User = get_user_model()


def _b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode()


def _vapid_pair():
    from py_vapid import Vapid
    v = Vapid()
    v.generate_keys()
    pub = v.public_key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    priv = v.private_key.private_numbers().private_value.to_bytes(32, 'big')
    return _b64(pub), _b64(priv)


PUB, PRIV = _vapid_pair()
PUSH_ON = override_settings(
    WEB_PUSH_VAPID_PUBLIC_KEY=PUB, WEB_PUSH_VAPID_PRIVATE_KEY=PRIV, WEB_PUSH_CONTACT='it@example.com',
)


class _Device:
    """A browser's push keys, so we can decrypt what Phoenix sends it."""

    def __init__(self, endpoint='https://fcm.googleapis.com/fcm/send/abc123'):
        self.private = ec.generate_private_key(ec.SECP256R1())
        self.auth = os.urandom(16)
        self.endpoint = endpoint
        self.p256dh = _b64(self.private.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint))

    def subscription(self):
        return {'endpoint': self.endpoint, 'keys': {'p256dh': self.p256dh, 'auth': _b64(self.auth)}}

    def decrypt(self, body):
        import http_ece
        return json.loads(http_ece.decrypt(body, private_key=self.private, auth_secret=self.auth, version='aes128gcm'))


def _response(code):
    r = MagicMock()
    r.status_code = code
    r.text = ''
    r.reason = 'x'
    return r


@PUSH_ON
class WebPushTests(TestCase):
    def setUp(self):
        self.tenant = Tenant.objects.create(name='Push Co')
        self.branch = Branch.objects.create(name='HQ', code='PQ1', tenant=self.tenant)
        self.user = User.objects.create_user(
            username='ada', email='a@x.com', password='pw12345678', tenant=self.tenant, branch=self.branch,
        )
        self.other = User.objects.create_user(
            username='bola', email='b@x.com', password='pw12345678', tenant=self.tenant, branch=self.branch,
        )
        self.in_app, _ = NotificationChannel.objects.get_or_create(
            code='in_app', defaults={'name': 'In-App', 'is_active': True})
        self.device = _Device()

    def _client(self, user):
        c = APIClient()
        c.force_authenticate(user)
        return c

    def _subscribe(self, user, device=None):
        return self._client(user).post('/api/notifications/push/subscribe/', (device or self.device).subscription(), format='json')

    def test_config_subscribe_unsubscribe(self):
        c = self._client(self.user)
        cfg = c.get('/api/notifications/push/config/', {'endpoint': self.device.endpoint}).data
        self.assertEqual((cfg['enabled'], cfg['public_key'], cfg['subscribed']), (True, PUB, False))
        self.assertEqual(self._subscribe(self.user).status_code, 200)
        self.assertTrue(c.get('/api/notifications/push/config/', {'endpoint': self.device.endpoint}).data['subscribed'])
        c.post('/api/notifications/push/unsubscribe/', {'endpoint': self.device.endpoint}, format='json')
        self.assertFalse(PushSubscription.objects.exists())

    def test_device_moves_to_whoever_logs_in_next(self):
        self._subscribe(self.user)
        self._subscribe(self.other)
        self.assertEqual(list(PushSubscription.objects.values_list('user__username', flat=True)), ['bola'])

    def test_bad_subscription_rejected(self):
        r = self._client(self.user).post('/api/notifications/push/subscribe/',
                                         {'endpoint': 'http://evil/x', 'keys': {'p256dh': 'a', 'auth': 'b'}}, format='json')
        self.assertEqual(r.status_code, 400)

    @override_settings(WEB_PUSH_VAPID_PUBLIC_KEY='', WEB_PUSH_VAPID_PRIVATE_KEY='')
    def test_off_until_keys_are_set(self):
        self.assertFalse(self._client(self.user).get('/api/notifications/push/config/').data['enabled'])
        self.assertEqual(self._subscribe(self.user).status_code, 503)

    def test_notification_reaches_the_phone_encrypted_and_signed(self):
        """Real encryption + VAPID signing; only the HTTP call to the push service is faked."""
        self._subscribe(self.user)
        from notifications.web_push import send_to_user
        with patch('pywebpush.requests.post', return_value=_response(201)) as post:
            sent = send_to_user(self.user.pk, title='Loan approved', body='Loan #12 was approved', url='/approvals', tag='n-1')
        self.assertEqual(sent, 1)
        (url,), kwargs = post.call_args
        self.assertEqual(url, self.device.endpoint)
        payload = self.device.decrypt(kwargs['data'])
        self.assertEqual(payload, {'title': 'Loan approved', 'body': 'Loan #12 was approved', 'url': '/approvals', 'tag': 'n-1'})
        auth = kwargs['headers']['Authorization']
        self.assertTrue(auth.startswith('vapid t='), auth)
        self.assertIn(f'k={PUB}', auth)
        self.assertIsNotNone(PushSubscription.objects.get().last_success_at)

    def test_gone_device_is_removed_and_failures_counted(self):
        from notifications.web_push import send_to_user
        self._subscribe(self.user)
        with patch('pywebpush.requests.post', return_value=_response(500)):
            send_to_user(self.user.pk, title='x', body='y')
        self.assertEqual(PushSubscription.objects.get().failure_count, 1)
        with patch('pywebpush.requests.post', return_value=_response(410)):
            send_to_user(self.user.pk, title='x', body='y')
        self.assertFalse(PushSubscription.objects.exists())

    def _notify(self, user, channel):
        with self.captureOnCommitCallbacks(execute=True):
            return Notification.objects.create(
                channel=channel, recipient_user=user, recipient_name=user.username, recipient_contact='',
                subject='Hello', message='World', priority='normal', status='pending',
                owner=user, branch=self.branch, tenant=self.tenant,
            )

    def test_new_in_app_notification_is_pushed_to_subscribed_users_only(self):
        with patch('notifications.tasks.send_web_push_task.apply_async') as queued:
            self._notify(self.user, self.in_app)        # not subscribed yet
            self.assertFalse(queued.called)
            self._subscribe(self.user)
            n = self._notify(self.user, self.in_app)
            queued.assert_called_once_with(args=[n.pk], retry=False)
            sms, _ = NotificationChannel.objects.get_or_create(code='sms', defaults={'name': 'SMS', 'is_active': True})
            queued.reset_mock()
            self._notify(self.user, sms)                # SMS reaches them another way
            self.assertFalse(queued.called)

    def test_task_sends_with_the_notification_text(self):
        from notifications.tasks import send_web_push_task
        self._subscribe(self.user)
        with patch('notifications.tasks.send_web_push_task.apply_async'):
            n = self._notify(self.user, self.in_app)
        with patch('pywebpush.requests.post', return_value=_response(201)) as post:
            send_web_push_task(n.pk)
        payload = self.device.decrypt(post.call_args.kwargs['data'])
        self.assertEqual((payload['title'], payload['body'], payload['url']), ('Hello', 'World', '/'))
