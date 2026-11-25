from django.test import SimpleTestCase
from django.urls import reverse


class HistoryPageTests(SimpleTestCase):
    def test_page_uses_real_endpoints_without_secret_data(self):
        response = self.client.get(reverse("game:history-page"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "game/history.html")
        for name in ("history", "history-player-search", "history-guesses", "history-hints"):
            self.assertContains(response, reverse(f"game:{name}"))
        self.assertContains(response, "Quem fez essa trajetória?")
        self.assertContains(response, "team-shield.svg")
        self.assertContains(response, "csrfmiddlewaretoken")
        self.assertContains(response, 'href="/history/" aria-current="page"')
        self.assertNotContains(response, "FalleN")
        self.assertNotContains(response, "secret_player")

    def test_navigation_preserves_other_modes(self):
        for path, label in (("/", "Clássico"), ("/logo/", "Logo"), ("/history/", "Histórico")):
            response = self.client.get(path)
            self.assertContains(response, f'href="{path}" aria-current="page">{label}</a>')
            self.assertContains(response, 'href="/history/"')
