"""Aplica somente URLs pesquisadas e revisadas, com conferência de ID e nome."""
import json
import os
from pathlib import Path
from datetime import datetime, timezone

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from game.logo_validation import validate_logo_url
from game.models import Team
from .import_players import atomic_report


def missing_url(value):
    return value is None or not value.strip()


class Command(BaseCommand):
    help = "Preenche somente logos ausentes a partir de manifesto revisado. Padrão: dry-run."

    def add_arguments(self, parser):
        parser.add_argument("manifest", type=Path)
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument("--dry-run", action="store_true")
        mode.add_argument("--apply", action="store_true")
        parser.add_argument("--report", type=Path, required=True)
        parser.add_argument("--backup", type=Path)

    def handle(self, *args, **options):
        if connection.vendor != "postgresql" or connection.settings_dict["HOST"] not in ("127.0.0.1", "localhost", "db"):
            raise CommandError("Este comando é restrito ao PostgreSQL local do projeto.")
        if not (connection.settings_dict["NAME"] == "csguess" or connection.settings_dict["NAME"].startswith("test_")):
            raise CommandError("Banco de destino não corresponde ao jogo local.")
        report_path, backup = options["report"], options["backup"]
        paths = [options["manifest"], report_path] + ([backup] if backup else [])
        if len({p.resolve() for p in paths}) != len(paths):
            raise CommandError("Manifesto, backup e relatório devem ter caminhos distintos.")
        if options["apply"] and (backup is None or backup.exists()):
            raise CommandError("Aplicação exige --backup em um caminho novo.")
        try:
            entries = json.loads(options["manifest"].read_text(encoding="utf-8"))
            ids = [row["id"] for row in entries]
            if len(ids) != len(set(ids)) or any(type(pk) is not int for pk in ids):
                raise ValueError("IDs ausentes, inválidos ou repetidos.")
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise CommandError(f"Manifesto inválido: {exc}") from exc
        report = {"executed_at": datetime.now(timezone.utc).isoformat(), "dry_run": not options["apply"],
                  "database": {k: connection.settings_dict[k] for k in ("HOST", "PORT", "NAME")}, "teams": []}
        plans, cache = [], {}
        teams = Team.objects.in_bulk(ids)
        for entry in entries:
            item = {**entry, "status": "pendente"}
            report["teams"].append(item)
            team = teams.get(entry["id"])
            if team is None or team.name != entry["expected_name"]:
                item["reason"] = f"ID/nome divergente; nome atual: {team.name if team else 'registro inexistente'}."
                continue
            item.update(name=team.name, previous_url=team.photo_url, stored_url=team.photo_url)
            if not missing_url(team.photo_url):
                item.update(status="já preenchido", reason="URL existente preservada.")
                continue
            if not entry.get("visually_verified") or not entry.get("photo_url") or not entry.get("image_sha256"):
                item["reason"] = entry.get("pending_reason", "Associação/imagem sem revisão visual confirmada.")
                continue
            try:
                url = entry["photo_url"]
                if url not in cache:
                    cache[url] = validate_logo_url(url)
                validation = cache[url]
                if validation["sha256"] != entry["image_sha256"]:
                    raise ValueError("Imagem mudou desde a revisão visual; requer nova conferência.")
                item["validation"] = validation
            except Exception as exc:
                item["reason"] = f"Falha na validação da imagem: {exc}"
                continue
            item.update(status="previsto", reason="Imagem e associação revisadas; URL ausente.")
            plans.append(item)
        if options["apply"]:
            with transaction.atomic():
                locked = {t.pk: t for t in Team.objects.select_for_update().filter(pk__in=[r["id"] for r in plans]).order_by("pk")}
                changes = []
                for item in plans:
                    team = locked.get(item["id"])
                    if team is None or team.name != item["expected_name"]:
                        item.update(status="pendente", reason="ID/nome mudou após o planejamento.")
                    elif not missing_url(team.photo_url):
                        item.update(status="já preenchido", stored_url=team.photo_url, reason="URL preenchida por outra operação; preservada.")
                    else:
                        changes.append((team, item))
                snapshot = {"created_at": report["executed_at"], "database": report["database"],
                            "teams": [{"id": t.pk, "name": t.name, "photo_url": t.photo_url} for t, _ in changes]}
                backup.parent.mkdir(parents=True, exist_ok=True)
                with os.fdopen(os.open(backup, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w", encoding="utf-8") as stream:
                    json.dump(snapshot, stream, ensure_ascii=False, indent=2)
                    stream.write("\n"); stream.flush(); os.fsync(stream.fileno())
                for team, item in changes:
                    updated = Team.objects.filter(pk=team.pk, name=team.name, photo_url=team.photo_url).update(photo_url=item["photo_url"])
                    if updated != 1:
                        raise CommandError("Registro mudou durante a aplicação; transação revertida.")
                    item.update(status="atualizado", stored_url=item["photo_url"], reason="Somente photo_url foi preenchido.")
            report["backup"] = str(backup)
        report["counts"] = {s: sum(t["status"] == s for t in report["teams"]) for s in ("previsto", "atualizado", "já preenchido", "pendente")}
        atomic_report(report_path, report)
        self.stdout.write(json.dumps(report["counts"], ensure_ascii=False))
