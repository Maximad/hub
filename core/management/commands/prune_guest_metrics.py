from django.core.management.base import BaseCommand

from core.services.guest_journey import prune


class Command(BaseCommand):
    help = 'Delete guest observations older than the most recent 35 business days.'

    def handle(self, *args, **options):
        self.stdout.write(f'Removed {prune()} expired observations.')
