"""
Web Push: in-app notifications also pop up on the phones / computers where
the user allowed Phoenix notifications (see PushSubscription), even when
Phoenix isn't open. Sent from a Celery task so a slow push service never
holds up the request that created the notification.
"""
import json
import logging

from django.conf import settings
from django.utils import timezone

logger = logging.getLogger(__name__)

# A subscription that keeps failing (other than "gone") is dropped after this many.
MAX_FAILURES = 5


def push_enabled():
    return bool(
        getattr(settings, 'WEB_PUSH_VAPID_PUBLIC_KEY', '')
        and getattr(settings, 'WEB_PUSH_VAPID_PRIVATE_KEY', '')
    )


def _contact():
    contact = (getattr(settings, 'WEB_PUSH_CONTACT', '') or '').strip()
    if contact and not contact.startswith(('mailto:', 'https:')):
        contact = f'mailto:{contact}'
    return contact or 'mailto:noreply@localhost'


# Where tapping a notification opens Phoenix, by what it's about.
_URLS_BY_MODEL = {
    'threads.thread': '/threads',
    'hr.weakgpsclockin': '/hr/attendance/locations',
}


def notification_url(notification):
    ct = getattr(notification, 'content_type', None)
    if ct is not None and f'{ct.app_label}.{ct.model}' == 'hr.weakgpsclockin':
        # Open Staff Locations on the day the proposals are for.
        from hr.models import WeakGpsClockIn
        p = WeakGpsClockIn.objects.filter(pk=getattr(notification, 'object_id', None)).first()
        return f'/hr/attendance/locations?date={p.date.isoformat()}' if p else '/hr/attendance/locations'
    if ct is not None:
        url = _URLS_BY_MODEL.get(f'{ct.app_label}.{ct.model}')
        if url:
            return url
    return '/'


def send_to_user(user_id, *, title, body, url='/', tag=None):
    """Send one notification to every device of `user_id`. Returns how many got it."""
    from pywebpush import WebPushException, webpush
    from .models import PushSubscription

    if not push_enabled():
        return 0
    payload = json.dumps({
        'title': (title or 'Phoenix')[:120],
        'body': (body or '')[:240],
        'url': url or '/',
        'tag': tag,
    })
    delivered = 0
    for sub in PushSubscription.objects.filter(user_id=user_id):
        try:
            webpush(
                subscription_info={
                    'endpoint': sub.endpoint,
                    'keys': {'p256dh': sub.p256dh, 'auth': sub.auth},
                },
                data=payload,
                vapid_private_key=settings.WEB_PUSH_VAPID_PRIVATE_KEY,
                vapid_claims={'sub': _contact()},
                ttl=24 * 60 * 60,
                timeout=10,
            )
        except WebPushException as exc:
            code = getattr(getattr(exc, 'response', None), 'status_code', None)
            if code in (404, 410):
                # The browser / app unsubscribed or was uninstalled.
                sub.delete()
                continue
            sub.failure_count += 1
            if sub.failure_count >= MAX_FAILURES:
                sub.delete()
            else:
                sub.save(update_fields=['failure_count'])
            logger.warning('Web push to subscription %s failed (%s): %s', sub.pk, code, exc)
            continue
        except Exception:
            logger.exception('Web push to subscription %s failed', sub.pk)
            continue
        sub.failure_count = 0
        sub.last_success_at = timezone.now()
        sub.save(update_fields=['failure_count', 'last_success_at'])
        delivered += 1
    return delivered


def send_notification(notification):
    """Push one in-app Notification to its recipient's devices."""
    if not notification.recipient_user_id:
        return 0
    return send_to_user(
        notification.recipient_user_id,
        title=notification.subject or 'Phoenix',
        body=notification.message,
        url=notification_url(notification),
        tag=f'notification-{notification.pk}',
    )
