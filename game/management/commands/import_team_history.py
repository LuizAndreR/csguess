"""Importação atômica do contrato de histórico v1 do coletor, sem coleta externa."""
from collections import Counter, defaultdict
from datetime import datetime
import hashlib
import json
from pathlib import Path
from uuid import UUID

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import URLValidator
from django.db import DatabaseError, connection, transaction
from django.utils import timezone

from game.models import Player, PlayerTeamHistory, Team
from .import_players import atomic_report

MODEL_FIELDS = ("source", "source_entry_id", "start_year", "start_month", "end_year", "end_month", "is_current", "condition_original")
FIELDS = set(MODEL_FIELDS) | {"game_version", "player_source", "player_source_id", "player_nick", "team_name", "team_source", "team_source_id", "team_source_url"}


def parse_document(document):
    if not isinstance(document, dict) or set(document) != {"schema_version", "exported_at", "passages"}:
        raise CommandError("Objeto deve conter schema_version, exported_at e passages.")
    if type(document["schema_version"]) is not int or document["schema_version"] != 1:
        raise CommandError("Exigido contrato de histórico schema_version=1.")
    try:
        instant = datetime.fromisoformat(document["exported_at"])
        if timezone.is_naive(instant):
            raise ValueError
    except (ValueError, TypeError):
        raise CommandError("exported_at deve incluir fuso horário.")
    if not isinstance(document["passages"], list) or not document["passages"]:
        raise CommandError("passages deve ser uma lista não vazia.")
    return document["passages"]


def validate_row(row):
    if not isinstance(row, dict) or set(row) != FIELDS:
        raise ValueError("Campos incompatíveis com o contrato de histórico v1.")
    for field in ("source", "source_entry_id", "player_source", "player_source_id", "team_name"):
        if not isinstance(row[field], str) or not row[field].strip():
            raise ValueError(f"{field} deve ser texto não vazio.")
    if row["source"] != "csguess-collector:team-history":
        raise ValueError("Namespace da passagem diferente do contrato do coletor.")
    if str(UUID(row["source_entry_id"])) != row["source_entry_id"]:
        raise ValueError("source_entry_id deve ser UUID canônico persistente.")
    if row["player_nick"] is not None and not isinstance(row["player_nick"], str):
        raise ValueError("player_nick deve ser texto ou null.")
    if row["game_version"] not in ("CS:GO", "CS2", "CS:GO/CS2"):
        raise ValueError("Versão do jogo não permitida.")
    if type(row["is_current"]) is not bool:
        raise ValueError("is_current deve ser booleano real.")
    for field, maximum in (("start_year", 9999), ("end_year", 9999), ("start_month", 12), ("end_month", 12)):
        value = row[field]
        if value is None and field.startswith("end_"):
            continue
        if type(value) is not int or not 1 <= value <= maximum:
            raise ValueError(f"{field} fora do intervalo permitido.")
    condition = row["condition_original"]
    if condition is not None and (not isinstance(condition, str) or condition.strip().casefold() not in ("", "inactive", "loan")):
        raise ValueError("Condição não permitida.")
    for field in ("team_source", "team_source_id", "team_source_url"):
        if row[field] is not None and (not isinstance(row[field], str) or not row[field].strip()):
            raise ValueError(f"{field} deve ser texto não vazio ou null.")
    if (row["team_source"] is None) != (row["team_source_id"] is None):
        raise ValueError("Identidade opcional do time incompleta.")
    if row["team_source_url"]:
        URLValidator(schemes=["http", "https"])(row["team_source_url"])


class Command(BaseCommand):
    help = "Importa histórico v1 por identidade da origem; dry-run somente leitura."

    def add_arguments(self, parser):
        parser.add_argument("input", type=Path)
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument("--report", type=Path, required=True)
        parser.add_argument("--backup", type=Path, help="Dump PostgreSQL custom anterior à importação; obrigatório para gravar.")

    def handle(self, *args, **options):
        path, report_path = options["input"], options["report"]
        if report_path.resolve() == path.resolve():
            raise CommandError("Relatório não pode substituir a entrada.")
        try:
            raw = path.read_bytes()
            rows = parse_document(json.loads(raw.decode("utf-8")))
        except (OSError, ValueError) as exc:
            raise CommandError(f"Arquivo inválido: {exc}") from exc
        if connection.vendor != "postgresql":
            raise CommandError("Importação exige PostgreSQL.")
        if not options["dry_run"]:
            try:
                with options["backup"].open("rb") as stream:
                    if stream.read(5) != b"PGDMP":
                        raise ValueError
            except (AttributeError, OSError, ValueError):
                raise CommandError("Informe --backup com um dump PostgreSQL custom válido antes de gravar.")
        report = {
            "schema_version": 1, "input": str(path), "input_sha256": hashlib.sha256(raw).hexdigest(),
            "dry_run": options["dry_run"], "database": {k: connection.settings_dict[k] for k in ("HOST", "PORT", "NAME")},
            "total_read": len(rows), "errors": [], "passages": [], "teams_created": [], "applied": False,
        }
        try:
            with transaction.atomic():
                with connection.cursor() as cursor:
                    if options["dry_run"]:
                        cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                    cursor.execute("SELECT pg_advisory_xact_lock(731946217)")
                self.process(rows, report, options["dry_run"])
                if report["errors"]:
                    raise CommandError(f"{len(report['errors'])} erro(s) ou ambiguidades; nada importado. Consulte o relatório.")
            report["applied"] = not options["dry_run"]
        except DatabaseError as exc:
            report["errors"].append({"reason": "Falha de banco; transação de importação revertida."})
            raise CommandError("Importação revertida por falha de banco. Consulte o relatório.") from exc
        finally:
            atomic_report(report_path, report)
        self.stdout.write(self.style.SUCCESS(
            f"{'Dry-run' if options['dry_run'] else 'Importação'}: {len(rows)} passagens; "
            f"{report['created']} novas, {report['updated']} atualizadas, {report['unchanged']} inalteradas; "
            f"{len(report['teams_created'])} equipes novas."
        ))

    def process(self, rows, report, dry_run):
        players = {(p.source, p.source_id): p for p in Player.objects.all()}
        teams = defaultdict(list)
        for team in Team.objects.all():
            teams[team.name.casefold()].append(team)
        existing = {(h.source, h.source_entry_id): h for h in PlayerTeamHistory.objects.all()}
        legacy_players = {h.player_id for h in existing.values() if h.source.startswith("legacy:")}
        pending_teams, changes, seen = {}, [], set()
        source_names, name_sources = defaultdict(set), defaultdict(set)
        for index, original in enumerate(rows, 1):
            ref = {"row": index, "source_entry_id": original.get("source_entry_id") if isinstance(original, dict) else None}
            try:
                validate_row(original)
                row = dict(original)
                key = row["source"], row["source_entry_id"]
                if key in seen:
                    raise ValueError("Identidade de passagem repetida no arquivo.")
                seen.add(key)
                player = players.get((row["player_source"], row["player_source_id"]))
                if player is None:
                    raise ValueError("Jogador não encontrado pela identidade da fonte; nick não é usado para associação.")
                if player.pk in legacy_players:
                    raise ValueError("Jogador com histórico legado sem correspondência explícita; revisão necessária.")
                name = row["team_name"].strip()
                name_key = name.casefold()
                if row["team_source"]:
                    identity = row["team_source"], row["team_source_id"]
                    source_names[identity].add(name_key)
                    name_sources[name_key].add(identity)
                    if len(source_names[identity]) > 1 or len(name_sources[name_key]) > 1:
                        raise ValueError("Identidade opcional e nomes dos times conflitantes; revisão necessária.")
                matches = teams.get(name_key, [])
                if len(matches) > 1:
                    raise ValueError("Mais de uma equipe corresponde ao nome; associação ambígua.")
                if matches:
                    team = matches[0]
                else:
                    if name_key not in pending_teams:
                        team = Team(name=name)  # Histórico não habilita equipes no modo Logo.
                        team.full_clean(validate_unique=False, validate_constraints=False)
                        pending_teams[name_key] = team
                    team = pending_teams[name_key]
                old = existing.get(key)
                if old is not None and old.player_id != player.pk:
                    raise ValueError("Identidade da passagem já pertence a outro jogador.")
                condition = row["condition_original"]
                row["condition_original"] = condition if condition and condition.strip() else None
                values = {field: row[field] for field in MODEL_FIELDS}
                changed = old is None or old.team_id != team.pk or team.pk is None or any(getattr(old, f) != v for f, v in values.items())
                instance = old or PlayerTeamHistory()
                for field, value in values.items():
                    setattr(instance, field, value)
                instance.player, instance.team = player, team
                instance.full_clean(exclude=["player", "team"], validate_unique=False, validate_constraints=False)
                action = "created" if old is None else "updated" if changed else "unchanged"
                changes.append((instance, action))
                report["passages"].append({**ref, "player_id": player.pk, "player_nick": player.nick, "team_name": team.name,
                    "team_source": row["team_source"], "team_source_id": row["team_source_id"], "team_source_url": row["team_source_url"],
                    "game_version": row["game_version"], "action": action})
            except (ValueError, ValidationError) as exc:
                report["errors"].append({**ref, "reason": str(exc)})
        counts = Counter(action for _, action in changes)
        report.update({action: counts[action] for action in ("created", "updated", "unchanged")})
        report["teams_created"] = sorted(t.name for t in pending_teams.values())
        if report["errors"] or dry_run:
            return
        Team.objects.bulk_create(list(pending_teams.values()))
        for history, _ in changes:
            history.team_id = history.team.pk
        PlayerTeamHistory.objects.bulk_create([h for h, action in changes if action == "created"], batch_size=500)
        PlayerTeamHistory.objects.bulk_update([h for h, action in changes if action == "updated"], ["team", *MODEL_FIELDS], batch_size=500)
