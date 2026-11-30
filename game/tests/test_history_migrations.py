from datetime import date

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.exceptions import IrreversibleError
from django.test import TransactionTestCase


class HistoryMigrationTests(TransactionTestCase):
    old = "0013_player_team_history"
    new = "0015_history_month_integrity"

    def migrate_to(self, name):
        executor = MigrationExecutor(connection)
        target = [("game", name)]
        executor.migrate(target)
        return executor.loader.project_state(target).apps

    def setUp(self):
        self.apps = self.migrate_to(self.old)
        self.addCleanup(self.migrate_to, MigrationExecutor(connection).loader.graph.leaf_nodes("game")[0][1])
        Team = self.apps.get_model("game", "Team")
        Player = self.apps.get_model("game", "Player")
        self.team = Team.objects.create(name="Equipe antiga", eligible_for_logo_mode=False)
        self.player = Player.objects.create(
            nick="Jogador", name="Nome", source="test", source_id="player-1",
            is_major_winner=False, team_id=self.team.pk,
        )
        self.History = self.apps.get_model("game", "PlayerTeamHistory")

    def test_conversion_preserves_keys_relations_and_other_tables(self):
        closed = self.History.objects.create(
            player_id=self.player.pk, team_id=self.team.pk,
            start_date=date(2024, 6, 23), end_date=date(2025, 3, 17),
            condition_original="inactive",
        )
        current = self.History.objects.create(
            player_id=self.player.pk, team_id=self.team.pk,
            start_date=date(2025, 4, 30), is_current=True,
            condition_original="",
        )
        before_player = self.apps.get_model("game", "Player").objects.get(pk=self.player.pk).__dict__.copy()
        before_player.pop("_state")
        before_team = self.apps.get_model("game", "Team").objects.get(pk=self.team.pk).__dict__.copy()
        before_team.pop("_state")

        apps = self.migrate_to(self.new)
        History = apps.get_model("game", "PlayerTeamHistory")
        self.assertEqual(History.objects.count(), 2)
        after = History.objects.get(pk=closed.pk)
        self.assertEqual((after.start_year, after.start_month, after.end_year, after.end_month), (2024, 6, 2025, 3))
        self.assertEqual((after.player_id, after.team_id), (self.player.pk, self.team.pk))
        self.assertEqual((after.source, after.source_entry_id), ("legacy:csguess:player-team-history", str(closed.pk)))
        self.assertEqual(after.condition_original, "inactive")
        after = History.objects.get(pk=current.pk)
        self.assertEqual((after.start_year, after.start_month, after.end_year, after.end_month), (2025, 4, None, None))
        self.assertTrue(after.is_current)
        self.assertEqual(after.source_entry_id, str(current.pk))
        self.assertIsNone(after.condition_original)
        self.assertEqual(apps.get_model("game", "Player").objects.values().get(pk=self.player.pk), before_player)
        self.assertEqual(apps.get_model("game", "Team").objects.values().get(pk=self.team.pk), before_team)
        # Sem dias recuperáveis, uma reversão com dados deve parar antes de alterar o esquema.
        with self.assertRaises(IrreversibleError):
            self.migrate_to(self.old)

    def test_inconsistent_legacy_history_aborts_without_changing_it(self):
        history = self.History.objects.create(
            player_id=self.player.pk, team_id=self.team.pk,
            start_date=date(2024, 1, 10), is_current=False,
        )
        try:
            with self.assertRaisesMessage(ValueError, "encerrados sem data de fim"):
                self.migrate_to(self.new)
            history.refresh_from_db()
            self.assertEqual(history.start_date, date(2024, 1, 10))
            self.assertIsNone(history.end_date)
            self.assertFalse(history.is_current)
        finally:
            # Corrigir apenas a fixture para permitir restaurar o esquema de testes.
            self.History.objects.filter(pk=history.pk).update(end_date=date(2024, 2, 15))

    def test_empty_table_stays_empty(self):
        apps = self.migrate_to(self.new)
        self.assertEqual(apps.get_model("game", "PlayerTeamHistory").objects.count(), 0)
