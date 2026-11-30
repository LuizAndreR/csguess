from django.contrib.admin.sites import site
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import DataError, IntegrityError, transaction
from django.db.models.deletion import Collector, ProtectedError
from django.test import RequestFactory, TestCase

from ..models import Player, PlayerTeamHistory, Team


class PlayerTeamHistoryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.team = Team.objects.create(name="Equipe de teste")
        cls.player = Player.objects.create(
            nick="Jogador", name="Nome Completo", nationalities=["BR"],
            roles=["rifle"], is_major_winner=False, source="test", source_id="history",
        )

    def history(self, **overrides):
        values = dict(
            player=self.player, team=self.team, start_year=2025, start_month=6,
            end_year=2026, end_month=1, source="test", source_entry_id="entry-1",
        )
        values.update(overrides)
        return PlayerTeamHistory(**values)

    def test_invalid_periods_rejected_by_model_save_and_bulk_create(self):
        invalid = [
            {"start_month": 0}, {"start_month": 13}, {"end_month": 0}, {"end_month": 13},
            {"start_year": 0}, {"start_year": -1}, {"start_year": 32768},
            {"end_year": 0}, {"end_year": -1}, {"end_year": 32768},
            {"end_year": None}, {"end_month": None},
            {"end_year": 2024, "end_month": 12},
            {"end_year": 2025, "end_month": 5},
            {"is_current": True},
            {"end_year": None, "end_month": None, "is_current": False},
            {"player": None}, {"team": None},
            {"source": ""}, {"source_entry_id": ""},
            {"source": "   "}, {"source_entry_id": "   "},
        ]
        for values in invalid:
            with self.subTest(values=values):
                with self.assertRaises(ValidationError):
                    self.history(**values).full_clean()
                with self.assertRaises(ValidationError):
                    self.history(**values).save()
                with self.assertRaises((IntegrityError, DataError)), transaction.atomic():
                    PlayerTeamHistory.objects.bulk_create([self.history(**values)])

    def test_valid_periods_and_presentation(self):
        for index, values in enumerate([
            {"end_year": 2025, "end_month": 6},
            {"end_year": None, "end_month": None, "is_current": True},
            {"start_year": 1, "start_month": 1, "end_year": 32767, "end_month": 12},
        ]):
            with self.subTest(values=values):
                history = self.history(source_entry_id=str(index), **values)
                history.save()
                history.refresh_from_db()
                self.assertEqual(history.start_year, values.get("start_year", 2025))
                self.assertNotIn("start_date", history.__dict__)
        self.assertEqual(self.history().period_display, "06/2025 – 01/2026")
        self.assertEqual(
            self.history(is_current=True, end_year=None, end_month=None).period_display,
            "06/2025 – Present",
        )

    def test_origin_identity_is_unique_and_supports_corrections(self):
        history = self.history()
        history.save()
        with self.assertRaises(ValidationError):
            self.history(team=self.team, start_month=7).full_clean()
        with self.assertRaises(IntegrityError), transaction.atomic():
            PlayerTeamHistory.objects.bulk_create([self.history(start_month=7)])
        original_pk = history.pk
        history.start_month = 8
        history.save()
        self.assertEqual(PlayerTeamHistory.objects.get(source="test", source_entry_id="entry-1").pk, original_pk)
        self.history(source="other").save()

    def test_query_update_and_bulk_update_cannot_bypass_integrity(self):
        history = self.history()
        history.save()
        for values in ({"end_month": None}, {"is_current": True}, {"start_month": 0}):
            with self.subTest(values=values):
                with self.assertRaises(IntegrityError), transaction.atomic():
                    PlayerTeamHistory.objects.filter(pk=history.pk).update(**values)
        history.end_year = 2024
        with self.assertRaises(IntegrityError), transaction.atomic():
            PlayerTeamHistory.objects.bulk_update([history], ["end_year"])
        second = self.history(source_entry_id="entry-2")
        second.save()
        with self.assertRaises(IntegrityError), transaction.atomic():
            PlayerTeamHistory.objects.filter(pk=second.pk).update(source_entry_id=history.source_entry_id)

    def test_repeated_teams_overlaps_and_multiple_current_records_are_allowed(self):
        for index, values in enumerate([
            {}, {"condition_original": "Loan"},
            {"is_current": True, "end_year": None, "end_month": None},
            {"is_current": True, "end_year": None, "end_month": None},
        ]):
            self.history(source_entry_id=str(index), **values).save()
        self.assertEqual(self.player.team_history.count(), 4)
        self.assertEqual(self.team.player_history.count(), 4)
        self.assertEqual(self.player.team_history.filter(is_current=True).count(), 2)
        self.player.refresh_from_db()
        self.assertEqual(self.player.career_status, "unknown")
        self.assertIsNone(self.player.team_id)

    def test_original_markings_are_preserved_and_absence_is_null(self):
        for index, marking in enumerate(("Inactive", "inactive", "Loan", "Stand-in", None, "", "  ")):
            with self.subTest(marking=marking):
                history = self.history(source_entry_id=str(index), condition_original=marking)
                history.save()
                history.refresh_from_db()
                self.assertEqual(history.condition_original, marking if marking and marking.strip() else None)
        with self.assertRaises(ValidationError):
            self.history(condition_original="x" * 51).full_clean()
        with self.assertRaises(IntegrityError), transaction.atomic():
            PlayerTeamHistory.objects.bulk_create([self.history(condition_original="")])

    def test_history_protects_player_and_team(self):
        self.history().save()
        for referenced in (self.player, self.team):
            with self.subTest(model=type(referenced).__name__):
                with self.assertRaises(ProtectedError):
                    Collector(using="default").collect([referenced])

    def test_save_avoids_constraint_queries_and_admin_uses_month_year(self):
        # Duas verificações das FKs e o INSERT; nenhuma consulta por CheckConstraint.
        with self.assertNumQueries(3):
            history = self.history()
            history.save()
        admin = site._registry[PlayerTeamHistory]
        self.assertEqual(admin.period(history), "06/2025 – 01/2026")
        request = RequestFactory().get("/admin/")
        request.user = get_user_model()(is_superuser=True, is_staff=True, is_active=True)
        form_class = admin.get_form(request)
        self.assertIn("start_month", form_class.base_fields)
        self.assertNotIn("start_date", form_class.base_fields)

    def test_invalid_numeric_input_is_validation_error(self):
        with self.assertRaises(ValidationError):
            self.history(start_year="ano inválido").full_clean()
