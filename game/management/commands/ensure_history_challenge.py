from datetime import date

from django.core.management.base import BaseCommand, CommandError

from game.history import NoHistoryCandidates, ensure_history_challenge


class Command(BaseCommand):
    help = "Garante somente o desafio do Histórico, sem refazer sorteios existentes."

    def add_arguments(self, parser):
        parser.add_argument("--date", type=date.fromisoformat)

    def handle(self, *args, **options):
        try:
            challenge = ensure_history_challenge(options["date"])
        except NoHistoryCandidates as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(self.style.SUCCESS(f"Histórico {challenge.date}: {challenge.public_id}"))
