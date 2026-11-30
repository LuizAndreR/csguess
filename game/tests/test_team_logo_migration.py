"""A flag habilita somente equipes anteriores à migração, sem alterar seus dados."""
from datetime import date

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


class TeamLogoEligibilityMigrationTests(TransactionTestCase):
    def migrate_to(self, name):
        executor = MigrationExecutor(connection)
        target = [("game", name)]
        executor.migrate(target)
        return executor.loader.project_state(target).apps

    def test_existing_records_are_preserved_and_only_existing_teams_enabled(self):
        latest = "0012_team_eligible_for_logo_mode"
        old_apps = self.migrate_to("0011_teamchallenge")
        current = MigrationExecutor(connection).loader.graph.leaf_nodes("game")[0][1]
        self.addCleanup(self.migrate_to, current)
        team = old_apps.get_model("game", "Team").objects.create(
            name="Equipe existente", photo_url="https://example.com/logo.png",
        )
        player = old_apps.get_model("game", "Player").objects.create(
            nick="Jogador", name="Nome Completo", team_id=team.pk,
            nationalities=["BR"], roles=["rifle"], years_active="2010 – Present",
            career_status="active", is_major_winner=False, source="test", source_id="1",
        )
        snapshot = {"id": player.pk, "current_team": team.name}
        old_apps.get_model("game", "DailyChallenge").objects.create(
            date=date(2026, 11, 13), secret_player_id=player.pk, secret_snapshot=snapshot,
        )
        old_apps.get_model("game", "TeamChallenge").objects.create(
            date=date(2026, 11, 13), secret_team_id=team.pk,
        )
        names = ("Team", "Player", "DailyChallenge", "TeamChallenge")
        before = {
            name: list(old_apps.get_model("game", name).objects.order_by("pk").values())
            for name in names
        }

        apps = self.migrate_to(latest)

        for name in names:
            fields = list(before[name][0])
            self.assertEqual(
                list(apps.get_model("game", name).objects.order_by("pk").values(*fields)),
                before[name],
            )
        Team = apps.get_model("game", "Team")
        self.assertTrue(Team.objects.get(pk=team.pk).eligible_for_logo_mode)
        self.assertFalse(Team.objects.create(name="Equipe nova").eligible_for_logo_mode)
