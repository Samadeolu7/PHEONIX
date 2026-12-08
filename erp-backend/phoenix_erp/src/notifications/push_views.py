"""Phone / browser notifications (Web Push): turn on, turn off, test."""
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from django.conf import settings

from .models import PushSubscription
from .web_push import push_enabled, send_to_user


class PushConfigView(APIView):
    """Whether push is set up on the server, its public key, and if this device is on."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        endpoint = request.query_params.get('endpoint')
        return Response({
            'enabled': push_enabled(),
            'public_key': settings.WEB_PUSH_VAPID_PUBLIC_KEY if push_enabled() else None,
            'subscribed': bool(endpoint) and PushSubscription.objects.filter(
                endpoint=endpoint, user=request.user,
            ).exists(),
            'devices': PushSubscription.objects.filter(user=request.user).count(),
        })


class PushSubscribeView(APIView):
    """Register this device for the signed-in user (moves it from whoever used it before)."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if not push_enabled():
            return Response({'error': 'Notifications are not set up on the server yet.'},
                            status=status.HTTP_503_SERVICE_UNAVAILABLE)
        endpoint = request.data.get('endpoint')
        keys = request.data.get('keys') or {}
        if not endpoint or not keys.get('p256dh') or not keys.get('auth'):
            return Response({'error': 'endpoint and keys are required.'}, status=status.HTTP_400_BAD_REQUEST)
        if not str(endpoint).startswith('https://'):
            return Response({'error': 'Invalid endpoint.'}, status=status.HTTP_400_BAD_REQUEST)
        PushSubscription.objects.update_or_create(
            endpoint=endpoint,
            defaults={
                'user': request.user,
                'p256dh': keys['p256dh'],
                'auth': keys['auth'],
                'user_agent': (request.META.get('HTTP_USER_AGENT') or '')[:255],
                'failure_count': 0,
            },
        )
        return Response({'subscribed': True})


class PushUnsubscribeView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        endpoint = request.data.get('endpoint')
        deleted = 0
        if endpoint:
            deleted, _ = PushSubscription.objects.filter(endpoint=endpoint, user=request.user).delete()
        return Response({'subscribed': False, 'removed': deleted})


class PushTestView(APIView):
    """Send a test notification to the signed-in user's devices."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if not push_enabled():
            return Response({'error': 'Notifications are not set up on the server yet.'},
                            status=status.HTTP_503_SERVICE_UNAVAILABLE)
        sent = send_to_user(
            request.user.pk,
            title='Notifications are on',
            body='You will get Phoenix notifications on this device.',
            url='/',
            tag='push-test',
        )
        return Response({'sent': sent})
