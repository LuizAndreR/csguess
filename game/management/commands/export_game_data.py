"""Exporta os cadastros locais tratados como fixtures versionáveis por tabela."""
import hashlib
import json
from pathlib import Path

from django.core import serializers
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils import timezone

from game.models import Team, Player, PlayerTeamHistory, PlayerPhoto
from .import_players import atomic_report

TABLES = ((Team, "teams"), (PlayerPhoto, "player_photos"), (Player, "players"), (PlayerTeamHistory, "player_team_history"))


class Command(BaseCommand):
    help = "Exporta os cadastros e fotos do PostgreSQL local, sem alterar o banco."

    def add_arguments(self, parser):
        parser.add_argument("--output", type=Path, default=Path("data"))

    def handle(self, *args, **options):
        database = connection.settings_dict
        if (connection.vendor != "postgresql" or database["HOST"] not in ("127.0.0.1", "localhost", "db")
                or not (database["NAME"] == "csguess" or database["NAME"].startswith("test_"))):
            raise CommandError("A exportação é restrita ao PostgreSQL local do CSGuess.")
        snapshots = []
        with transaction.atomic():
            # Todas as tabelas são lidas na mesma versão do banco. Escritas são proibidas.
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            for model, folder in TABLES:
                records = json.loads(serializers.serialize(
                    "json", model.objects.order_by("pk"), ensure_ascii=False,
                ))
                snapshots.append((model, folder, records))
        manifest = {"schema_version": 1, "format": "django-fixtures",
                    "exported_at": timezone.now().isoformat(), "tables": []}
        for model, folder, records in snapshots:
            relative = Path(folder) / "data.json"
            target = options["output"] / relative
            atomic_report(target, records)
            manifest["tables"].append({
                "model": model._meta.label_lower, "table": model._meta.db_table,
                "file": relative.as_posix(), "count": len(records),
                "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
            })
            self.stdout.write(f"{model._meta.db_table}: {len(records)} registros → {target}")
        atomic_report(options["output"] / "manifest.json", manifest)
