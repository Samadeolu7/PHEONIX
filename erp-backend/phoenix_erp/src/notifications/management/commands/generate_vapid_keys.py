"""Print a new Web Push (VAPID) key pair for the WEB_PUSH_* settings."""
import base64

from django.core.management.base import BaseCommand


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode()


class Command(BaseCommand):
    help = (
        'Generate the key pair Phoenix signs phone notifications with. Put the '
        'printed values in the server environment once and keep them: changing '
        'them later means everyone has to allow notifications again.'
    )

    def handle(self, *args, **options):
        from cryptography.hazmat.primitives import serialization
        from py_vapid import Vapid

        vapid = Vapid()
        vapid.generate_keys()
        public = vapid.public_key.public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint,
        )
        private = vapid.private_key.private_numbers().private_value.to_bytes(32, 'big')
        self.stdout.write(f'WEB_PUSH_VAPID_PUBLIC_KEY={_b64(public)}')
        self.stdout.write(f'WEB_PUSH_VAPID_PRIVATE_KEY={_b64(private)}')
        self.stdout.write('WEB_PUSH_CONTACT=mailto:it@your-company.example   # set a real address')
        self.stderr.write(self.style.WARNING(
            'Keep the private key secret (server environment only, never in git).'
        ))
