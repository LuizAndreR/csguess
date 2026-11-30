import json
from pathlib import Path
import tempfile
from io import StringIO

from django.core.management import call_command, CommandError
from django.test import TransactionTestCase

from ..models import Player, PlayerTeamHistory, Team


class ImportTeamHistoryTests(TransactionTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.input = self.root / "input.json"
        self.report = self.root / "report.json"
        self.backup = self.root / "test.dump"
        self.backup.write_bytes(b"PGDMP-test-fixture")
        self.player = Player.objects.create(nick="Jogador", name="Nome", source="test", source_id="123", is_major_winner=False)
        self.row = dict(
            source="csguess-collector:team-history", source_entry_id="0140e57d-cdee-48e6-8389-c86830b8f951",
            game_version="CS:GO", player_source="test", player_source_id="123", player_nick="Nome apenas informativo",
            team_name="Equipe histórica", team_source=None, team_source_id=None, team_source_url=None,
            start_year=2020, start_month=1, end_year=2021, end_month=1, is_current=False, condition_original=None,
        )

    def run_import(self, rows=None, dry_run=False, backup=True):
        self.input.write_text(json.dumps(dict(schema_version=1, exported_at="2026-11-24T12:00:00+00:00", passages=rows or [self.row])))
        kwargs = dict(dry_run=dry_run, report=self.report, stdout=StringIO())
        if backup:
            kwargs["backup"] = self.backup
        call_command("import_team_history", self.input, **kwargs)
        return json.loads(self.report.read_text())

    def test_dry_run_does_not_create_teams_or_history(self):
        report = self.run_import(dry_run=True)
        self.assertFalse(report["applied"])
        self.assertEqual(report["created"], 1)
        self.assertEqual(Team.objects.count(), 0)
        self.assertEqual(PlayerTeamHistory.objects.count(), 0)

    def test_apply_reimport_and_correction_keep_history_id(self):
        self.run_import()
        history = PlayerTeamHistory.objects.get()
        pk = history.pk
        team = history.team
        self.assertFalse(team.eligible_for_logo_mode)
        report = self.run_import()
        self.assertEqual(report["unchanged"], 1)
        self.row.update(start_month=3, condition_original="inactive")
        report = self.run_import()
        self.assertEqual(report["updated"], 1)
        history.refresh_from_db()
        self.assertEqual((history.pk, history.start_month, history.condition_original), (pk, 3, "inactive"))
        self.player.refresh_from_db()
        self.assertIsNone(self.player.team_id)
        self.assertEqual(self.player.career_status, "unknown")

    def test_ambiguous_team_or_missing_player_blocks_everything(self):
        Team.objects.create(name="Equipe histórica")
        Team.objects.create(name="EQUIPE HISTÓRICA")
        with self.assertRaises(CommandError):
            self.run_import()
        self.assertEqual(PlayerTeamHistory.objects.count(), 0)
        report = json.loads(self.report.read_text())
        self.assertTrue(report["errors"])
        self.assertFalse(report["applied"])
        self.row["player_source_id"] = "unknown"
        with self.assertRaises(CommandError):
            self.run_import(dry_run=True)

    def test_invalid_period_duplicate_and_condition_block_all_writes(self):
        for changes in ({"start_month": True}, {"end_month": None}, {"end_year": 2019}, {"is_current": True}, {"condition_original": "Coach"}, {"game_version": "CS 1.6"}):
            with self.subTest(changes=changes), self.assertRaises(CommandError):
                self.run_import([self.row, {**self.row, "source_entry_id": "c2b23a8e-6081-4916-87b9-9b6d643d0a6e", **changes}])
            self.assertEqual(Team.objects.count(), 0)
            self.assertEqual(PlayerTeamHistory.objects.count(), 0)
        with self.assertRaises(CommandError):
            self.run_import([self.row, self.row])

    def test_repeated_passages_preserved_and_existing_team_untouched(self):
        team = Team.objects.create(name="Equipe histórica", eligible_for_logo_mode=True, photo_url="https://example.com/a.png")
        self.run_import([self.row, {**self.row, "source_entry_id": "c2b23a8e-6081-4916-87b9-9b6d643d0a6e", "condition_original": "Loan"}])
        self.assertEqual(PlayerTeamHistory.objects.count(), 2)
        team.refresh_from_db()
        self.assertTrue(team.eligible_for_logo_mode)
        self.assertEqual(team.photo_url, "https://example.com/a.png")

    def test_backup_required_for_write_but_not_dry_run(self):
        with self.assertRaises(CommandError):
            self.run_import(backup=False)
        self.run_import(dry_run=True, backup=False)

    def test_explicit_current_and_optional_team_identity(self):
        self.row.update(is_current=True, end_year=None, end_month=None, condition_original="  ", team_source="test", team_source_id="remote-id")
        self.run_import()
        history = PlayerTeamHistory.objects.get()
        self.assertTrue(history.is_current)
        self.assertIsNone(history.condition_original)
        self.assertNotEqual(str(history.team_id), "remote-id")
