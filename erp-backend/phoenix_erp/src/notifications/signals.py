"""Send each new in-app notification to the recipient's phones too (Web Push)."""
import logging

from django.db import transaction
from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import Notification, PushSubscription
from .web_push import push_enabled

logger = logging.getLogger(__name__)


@receiver(post_save, sender=Notification, dispatch_uid='notifications_web_push')
def push_new_in_app_notification(sender, instance, created, **kwargs):
    if not created or not instance.recipient_user_id or not push_enabled():
        return
    channel = getattr(instance, 'channel', None)
    if channel is not None and getattr(channel, 'code', None) != 'in_app':
        return  # SMS / email etc. reach the person their own way
    # Only queue work for people who allowed notifications on a device.
    if not PushSubscription.objects.filter(user_id=instance.recipient_user_id).exists():
        return

    notification_id = instance.pk

    def queue():
        from .tasks import send_web_push_task
        try:
            # retry=False: never hang the request if the broker is down.
            send_web_push_task.apply_async(args=[notification_id], retry=False)
        except Exception:
            logger.exception('Could not queue web push for notification %s', notification_id)

    transaction.on_commit(queue)
