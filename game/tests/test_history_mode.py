from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
import json
from io import StringIO
from threading import Barrier
from unittest.mock import patch

from django.db import IntegrityError, close_old_connections, transaction
from django.core.management import call_command, CommandError
from django.test import Client, TestCase, TransactionTestCase
from django.urls import reverse

from ..history import (COOKIE_NAME, NoHistoryCandidates, ensure_history_challenge,
                      public_passage, team_abbreviation, valid_passages)
from ..models import DailyChallenge, HistoryChallenge, Player, PlayerPhoto, PlayerTeamHistory, Team
from ..services import ensure_daily_challenge, local_date


def player(n=1, **values):
    return Player.objects.create(**{
        "nick": f"Player{n}", "name": f"Nome Sobrenome Completo{n}", "source": "test", "source_id": str(n),
        "nationalities": ["BR"], "roles": ["rifle"], "career_status": "active",
        "years_active": "2010 – Present", "photo": PlayerPhoto.objects.create(source_url=f"https://example.com/p{n}.png"), "is_major_winner": False,
        **values,
    })


def passage(p, **values):
    team = values.pop("team", None) or Team.objects.get_or_create(name="SK Gaming")[0]
    return PlayerTeamHistory.objects.create(**{
        "player": p, "team": team, "start_year": 2020, "start_month": 1, "is_current": True,
        "source": "test", "source_entry_id": f"history-{p.pk}-{PlayerTeamHistory.objects.count()}", **values,
    })


class HistoryChallengeTests(TestCase):
    def test_history_only_command_is_idempotent_and_does_not_create_classic(self):
        passage(player())
        first, second = StringIO(), StringIO()
        call_command("ensure_history_challenge", stdout=first)
        call_command("ensure_history_challenge", stdout=second)
        self.assertEqual(first.getvalue(), second.getvalue())
        self.assertEqual(HistoryChallenge.objects.count(), 1)
        self.assertEqual(DailyChallenge.objects.count(), 0)

    def test_persisted_unique_and_no_dependency_on_classic(self):
        p = player()
        passage(p)
        history = ensure_history_challenge()
        classic = ensure_daily_challenge()
        self.assertEqual(history.secret_player_id, classic.secret_player_id)
        self.assertEqual(ensure_history_challenge().pk, history.pk)
        with self.assertRaises(IntegrityError), transaction.atomic():
            HistoryChallenge.objects.create(date=history.date, secret_player=p, secret_snapshot={})

    def test_exact_previous_seven_days_window(self):
        p = player()
        passage(p)
        day = date(2026, 11, 25)
        for offset, blocked in ((-8, False), (-7, True), (-1, True), (1, False)):
            with self.subTest(offset=offset):
                HistoryChallenge.objects.all().delete()
                HistoryChallenge.objects.create(date=day+timedelta(days=offset), secret_player=p, secret_snapshot={})
                if blocked:
                    with self.assertRaises(NoHistoryCandidates):
                        ensure_history_challenge(day)
                else:
                    self.assertEqual(ensure_history_challenge(day).secret_player_id, p.pk)

    def test_classic_block_does_not_affect_history(self):
        p = player()
        passage(p)
        DailyChallenge.objects.create(date=local_date()-timedelta(days=1), secret_player=p, secret_snapshot={})
        self.assertEqual(ensure_history_challenge().secret_player_id, p.pk)

    def test_only_history_required_including_retired_and_no_logo_flag(self):
        no_history = player(1)
        retired = player(2, career_status="retired", roles=[], years_active="")
        passage(retired)
        self.assertEqual(ensure_history_challenge().secret_player_id, retired.pk)
        self.assertFalse(Team.objects.get().eligible_for_logo_mode)
        self.assertNotEqual(no_history.pk, retired.pk)

    def test_invalid_history_is_not_a_candidate(self):
        p = player()
        passage(p)
        with patch.object(PlayerTeamHistory, "full_clean", side_effect=ValueError("invalid")):
            with self.assertRaises(NoHistoryCandidates):
                ensure_history_challenge()

    def test_no_candidates_controlled_and_logged(self):
        player()
        with self.assertLogs("game.history", level="ERROR"), self.assertRaises(NoHistoryCandidates):
            ensure_history_challenge()
        self.assertEqual(HistoryChallenge.objects.count(), 0)

    def test_midnight_uses_brasilia(self):
        p = player()
        passage(p)
        passage(player(2))
        with patch("game.services.timezone.now", return_value=datetime(2026, 11, 25, 2, 59, tzinfo=timezone.utc)):
            first = ensure_history_challenge()
            self.assertEqual(first.date, date(2026, 11, 24))
        with patch("game.services.timezone.now", return_value=datetime(2026, 11, 25, 3, 0, tzinfo=timezone.utc)):
            second = ensure_history_challenge()
            self.assertEqual(second.date, date(2026, 11, 25))
            self.assertNotEqual(first.pk, second.pk)

    def test_passages_are_separate_ordered_and_originals_unchanged(self):
        p = player()
        current = passage(p, start_year=2025, start_month=2)
        inactive = passage(p, start_year=2022, start_month=1, end_year=2023, end_month=3,
                           is_current=False, condition_original="iNaCtIvE")
        loan = passage(p, start_year=2021, start_month=12, end_year=2022, end_month=4,
                       is_current=False, condition_original="Loan")
        rows = list(valid_passages())
        self.assertEqual([r.pk for r in rows], [loan.pk, inactive.pk, current.pk])
        self.assertEqual([public_passage(r)["condition"] for r in rows], ["Empréstimo", "Banco", None])
        self.assertIsNone(public_passage(current)["end_year"])
        inactive.refresh_from_db()
        self.assertEqual(inactive.condition_original, "iNaCtIvE")
        self.assertEqual(team_abbreviation(inactive.team), "SK")
        self.assertEqual(team_abbreviation(Team(name="Luminosity")), "LG")
        self.assertEqual(team_abbreviation(Team(name="Example Gaming")), "EG")
        self.assertEqual(team_abbreviation(Team(name="Example")), "EXA")


class HistoryAPITests(TestCase):
    def setUp(self):
        self.secret = player(1, nick="SecretIdentity", name="Secret Full Name", nationalities=["JP"])
        passage(self.secret)
        self.others = [player(n) for n in range(2, 14)]
        self.state_url = reverse("game:history")
        self.guess_url = reverse("game:history-guesses")
        self.hint_url = reverse("game:history-hints")
        self.search_url = reverse("game:history-player-search")

    def state(self):
        return self.client.get(self.state_url)

    def guess(self, pk, **extra):
        return self.client.post(self.guess_url, data=json.dumps({"challenge_date": str(local_date()), "player_id": pk, **extra}), content_type="application/json")

    def hint(self, key, client=None):
        return (client or self.client).post(self.hint_url, data=json.dumps({"challenge_date": str(local_date()), "hint": key}), content_type="application/json")

    def test_state_creates_on_demand_and_never_leaks_secret(self):
        response = self.state()
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(HistoryChallenge.objects.count(), 1)
        self.assertEqual(data["attempts"], 0)
        self.assertEqual(data["history"][0]["team"]["abbreviation"], "SK")
        self.assertEqual(set(data["history"][0]), {"team", "start_year", "start_month", "end_year", "end_month", "is_current", "condition"})
        for value in (self.secret.nick, self.secret.name, self.secret.photo.source_url, '"JP"', '"secret_player"', '"source_id"'):
            self.assertNotIn(value, response.content.decode())
        self.assertNotIn("victory", data)
        self.assertNotIn("value", data["hints"]["nationalities"])
        self.assertTrue(response.cookies[COOKIE_NAME]["httponly"])
        self.assertEqual(response["Cache-Control"], "no-store")
        self.assertEqual(self.state().json()["challenge_id"], data["challenge_id"])

    def test_valid_guess_short_name_restore_win_and_no_more_guesses(self):
        self.state()
        response = self.guess(self.others[0].pk)
        self.assertEqual(response.status_code, 201)
        self.assertFalse(response.json()["correct"])
        self.assertEqual(response.json()["player"]["name"], "Nome Sobrenome")
        self.assertNotIn("message", response.json())
        self.assertEqual(self.state().json()["guesses"][0]["player"]["id"], self.others[0].pk)
        self.assertEqual(self.guess(self.others[0].pk).json()["error"]["code"], "duplicate_guess")
        self.assertEqual(self.state().json()["attempts"], 1)
        won = self.guess(self.secret.pk).json()
        self.assertTrue(won["correct"])
        self.assertEqual(won["state"], "completed")
        self.assertEqual(won["victory"]["player"]["nick"], self.secret.nick)
        self.assertEqual(self.guess(self.others[1].pk).json()["error"]["code"], "match_completed")
        self.assertEqual(self.state().json()["attempts"], 2)
        self.others[0].refresh_from_db()
        self.assertIn("Completo", self.others[0].name)

    def test_hints_require_five_and_ten_errors_and_explicit_request(self):
        self.state()
        for index, p in enumerate(self.others[:10], 1):
            data = self.guess(p.pk).json()
            self.assertNotIn("value", data["hints"]["nationalities"])
            self.assertNotIn("value", data["hints"]["roles"])
            self.assertEqual(data["hints"]["nationalities"]["available"], index >= 5)
            self.assertEqual(data["hints"]["roles"]["available"], index >= 10)
            if index == 4:
                self.assertEqual(self.hint("nationalities").json()["error"]["code"], "hint_locked")
            if index == 9:
                self.assertEqual(self.hint("roles").json()["error"]["code"], "hint_locked")
        revealed = self.hint("nationalities").json()
        self.assertEqual(revealed["hints"]["nationalities"]["value"], ["JP"])
        self.assertEqual(self.hint("roles").json()["hints"]["roles"]["value"], ["rifle"])
        self.assertTrue(self.state().json()["hints"]["nationalities"]["revealed"])
        self.assertEqual(self.state().json()["hints"]["roles"]["value"], ["rifle"])
        self.assertEqual(self.hint("current_team").json()["error"]["code"], "invalid_hint")
        self.assertEqual(self.state().json()["attempts"], 10)
        other = Client()
        other.get(self.state_url)
        self.assertEqual(self.hint("nationalities", other).json()["error"]["code"], "hint_locked")
        self.assertNotIn("value", other.get(self.state_url).json()["hints"]["nationalities"])

    def test_roles_hint_uses_snapshot_and_preserves_multiple_roles(self):
        self.secret.roles = ["rifle", "igl"]
        self.secret.save(update_fields=["roles"])
        self.state()
        for p in self.others[:10]:
            self.guess(p.pk)
        self.secret.roles = ["awp"]
        self.secret.save(update_fields=["roles"])
        self.assertEqual(self.hint("roles").json()["hints"]["roles"]["value"], ["rifle", "igl"])

    def test_roles_hint_works_with_existing_challenge_and_old_hint_cookie(self):
        from django.core import signing
        from ..history import COOKIE_SALT

        state = self.state().json()
        challenge = HistoryChallenge.objects.get()
        challenge.secret_snapshot.pop("roles")
        challenge.secret_snapshot["current_team"] = "No team"
        challenge.save(update_fields=["secret_snapshot"])
        self.client.cookies[COOKIE_NAME] = signing.dumps(
            {"challenge": state["challenge_id"], "players": [p.pk for p in self.others[:10]],
             "revealed_hints": ["nationalities", "current_team"]}, salt=COOKIE_SALT,
        )
        data = self.state().json()
        self.assertEqual(data["attempts"], 10)
        self.assertTrue(data["hints"]["nationalities"]["revealed"])
        self.assertFalse(data["hints"]["roles"]["revealed"])
        self.assertNotIn("current_team", data["hints"])
        self.assertEqual(self.hint("roles").json()["hints"]["roles"]["value"], ["rifle"])
        self.assertTrue(self.state().json()["hints"]["roles"]["revealed"])

    def test_invalid_and_duplicate_guesses_do_not_unlock_hints(self):
        self.state()
        for p in self.others[:4]:
            self.guess(p.pk)
        for pk in (True, 0, -1, "1", 999999999):
            self.assertEqual(self.guess(pk).status_code, 400)
        self.assertEqual(self.guess(self.others[0].pk).status_code, 409)
        self.assertEqual(self.guess(self.others[4].pk, attempts=100).status_code, 400)
        self.assertEqual(self.state().json()["attempts"], 4)
        self.assertEqual(self.hint("nationalities").status_code, 409)

    def test_winning_attempt_is_not_an_error_and_foreign_salt_is_rejected(self):
        from django.core import signing
        from ..progress import COOKIE_SALT as CLASSIC_SALT
        state = self.state().json()
        self.client.cookies[COOKIE_NAME] = signing.dumps(
            {"challenge": state["challenge_id"], "players": [p.pk for p in self.others[:10]]},
            salt=CLASSIC_SALT,
        )
        self.assertEqual(self.state().json()["attempts"], 0)
        for p in self.others[:4]:
            self.guess(p.pk)
        won = self.guess(self.secret.pk).json()
        self.assertEqual(won["attempts"], 5)
        self.assertFalse(won["hints"]["nationalities"]["available"])

    def test_search_has_no_classic_filters_and_preserves_ids(self):
        retired = player(50, nick="r0pz", career_status="retired", roles=[], years_active="")
        same_nick = player(51, nick="r0pz")
        response = self.client.get(self.search_url, {"q": "ropz"})
        self.assertEqual({p["id"] for p in response.json()["players"]}, {retired.pk, same_nick.pk})
        self.state()
        self.guess(retired.pk)
        self.assertEqual([p["id"] for p in self.client.get(self.search_url, {"q": "ropz"}).json()["players"]], [same_nick.pk])
        self.assertEqual(self.client.get(self.search_url, {"q": "a"}).status_code, 400)
        self.assertEqual(self.client.get(self.search_url, {"q": "a"*101}).status_code, 400)

    def test_separate_mode_cookies_bad_cookie_and_new_day(self):
        self.state()
        self.guess(self.others[0].pk)
        self.client.cookies["csguess_classic_progress"] = self.client.cookies[COOKIE_NAME].value
        self.client.cookies["csguess_logo_progress"] = self.client.cookies[COOKIE_NAME].value
        self.assertEqual(self.state().json()["attempts"], 1)
        self.client.cookies[COOKIE_NAME] = "tampered"
        self.assertEqual(self.state().json()["attempts"], 0)
        passage(self.others[1])
        with patch("game.services.timezone.now", return_value=datetime.combine(local_date()+timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc)+timedelta(hours=4)):
            self.assertEqual(self.state().json()["attempts"], 0)

    def test_methods_csrf_session_and_stale_date(self):
        self.assertEqual(self.guess(self.others[0].pk).json()["error"]["code"], "session_required")
        self.assertEqual(self.client.post(self.state_url).status_code, 405)
        self.assertEqual(self.client.get(self.guess_url).status_code, 405)
        self.assertEqual(self.client.get(self.hint_url).status_code, 405)
        self.state()
        self.assertEqual(self.guess(self.others[0].pk, challenge_date="2000-01-01").json()["error"]["code"], "challenge_changed")
        self.assertEqual(self.hint("unknown").status_code, 400)
        self.assertEqual(self.client.post(self.hint_url, data="not-json", content_type="application/json").status_code, 400)
        self.assertEqual(self.client.post(self.hint_url, data="x", content_type="text/plain").status_code, 415)
        client = Client(enforce_csrf_checks=True)
        client.get(self.state_url)
        self.assertEqual(client.post(self.guess_url, data=json.dumps({"challenge_date": str(local_date()), "player_id": self.secret.pk}), content_type="application/json").status_code, 403)

    def test_no_candidates_is_503(self):
        PlayerTeamHistory.objects.all().delete()
        self.assertEqual(self.state().status_code, 503)
        self.assertEqual(HistoryChallenge.objects.count(), 0)


class HistoryConcurrencyTests(TransactionTestCase):
    def test_two_creators_return_same_challenge(self):
        passage(player())
        barrier = Barrier(2)
        def create():
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                return ensure_history_challenge().pk
            finally:
                close_old_connections()
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(create) for _ in range(2)]
            ids = [future.result(timeout=20) for future in futures]
        self.assertEqual(ids[0], ids[1])
        self.assertEqual(HistoryChallenge.objects.count(), 1)
