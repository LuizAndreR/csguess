"""Teste opcional com cópia dos dados reais e Chrome, sempre em banco de testes."""
import hashlib
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import skipUnless
from unittest.mock import patch

from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core import serializers
from django.test import override_settings

from ..history import ensure_history_challenge
from ..models import Player, PlayerTeamHistory, Team
from ..services import local_date


@skipUnless(os.getenv("CSGUESS_HISTORY_BROWSER_TESTS") == "1", "Chrome/Playwright e fixture real opcionais")
class HistoryBrowserTests(StaticLiveServerTestCase):
    def setUp(self):
        fixture = Path(os.environ["CSGUESS_HISTORY_FIXTURE"])
        for item in serializers.deserialize("json", fixture.read_text()):
            item.save()
        candidates = Player.objects.filter(team_history__condition_original__iexact="loan").filter(
            team_history__condition_original__iexact="inactive").distinct().order_by("pk")
        self.secret = next(p for p in candidates if p.team_history.exclude(team__photo_url="").exists())
        with patch("game.history.secrets.choice", return_value=self.secret.pk):
            self.challenge = ensure_history_challenge()
        from ..services import ensure_daily_challenge
        from ..logo import ensure_logo_challenge
        logo_settings = override_settings(TEAM_LOGO_DIR=Path(os.environ["CSGUESS_HISTORY_LOGOS"]))
        logo_settings.enable()
        self.addCleanup(logo_settings.disable)
        ensure_daily_challenge()
        ensure_logo_challenge()
        self.expected = list(self.secret.team_history.select_related("team").order_by("start_year", "start_month", "pk"))
        self.expected_roles = self.secret.roles
        self.wrong = list(Player.objects.exclude(pk=self.secret.pk).order_by("pk")[:10])
        self.next_day = local_date() + timedelta(days=1)

    def test_desktop_mobile_gameplay_recovery_and_images(self):
        from playwright.sync_api import sync_playwright
        logos = Path(os.environ["CSGUESS_HISTORY_LOGOS"])
        known_images = {}
        for team in Team.objects.exclude(photo_url=""):
            path = logos / (hashlib.sha256(team.photo_url.encode()).hexdigest()[:20]+".png")
            if path.exists():
                known_images[team.photo_url] = path.read_bytes()
        self.assertTrue(known_images)
        errors = []
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.getenv("CSGUESS_CHROME_PATH", "/opt/google/chrome/chrome"), headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
            context = browser.new_context(viewport={"width":1280,"height":1100})
            def image_route(route):
                if route.request.url in known_images:
                    route.fulfill(status=200,content_type="image/png",body=known_images[route.request.url])
                else:
                    route.continue_()
            context.route("**/*", image_route)
            page = context.new_page()
            page.on("pageerror",lambda error: errors.append(str(error)))
            guess_posts = []
            page.on("request",lambda request: guess_posts.append(request.url) if request.method=="POST" and "/game/history/guesses/" in request.url else None)
            hint_posts = []
            page.on("request",lambda request: hint_posts.append(request.url) if request.method=="POST" and "/game/history/hints/" in request.url else None)
            url = self.live_server_url+"/history/"
            page.goto(url)
            page.wait_for_function("document.querySelector('#player-search').disabled === false")
            self.assertEqual(page.locator(".passage").count(),len(self.expected))
            self.assertEqual(page.locator(".passage-copy strong").all_text_contents(),[p.team.name for p in self.expected])
            self.assertIn("Banco",page.locator(".passage-condition").all_text_contents())
            self.assertIn("Empréstimo",page.locator(".passage-condition").all_text_contents())
            self.assertGreater(page.locator(".team-placeholder").count(),0)
            page.wait_for_function("[...document.querySelectorAll('.history-team-logo')].some(i => i.complete && i.naturalWidth > 0)")
            self.assertEqual(page.locator(".trajectory").evaluate("e => getComputedStyle(e).gridTemplateColumns.split(' ').length"),4)
            for size in (375,320):
                page.set_viewport_size({"width":size,"height":900})
                self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"),size)
            page.screenshot(path="/tmp/csguess-history-mobile.png",full_page=True)
            page.set_viewport_size({"width":1280,"height":1100})
            page.screenshot(path="/tmp/csguess-history-desktop.png",full_page=True)

            def choose_and_send(player, expected_count):
                field = page.locator("#player-search")
                field.wait_for(state="visible")
                with page.expect_response(lambda r: "/game/history/players/search/" in r.url and r.request.method=="GET") as result:
                    field.fill(player.nick)
                options = result.value.json()["players"]
                index = next(i for i,p in enumerate(options) if p["id"]==player.pk)
                page.locator("#suggestions li").first.wait_for()
                for _ in range(index+1):
                    field.press("ArrowDown")
                field.press("Enter")
                before_posts = len(guess_posts)
                page.locator("#guess-submit").click(click_count=2 if expected_count==1 else 1)
                page.wait_for_function("n => document.querySelectorAll('.history-guess').length === n && !document.querySelector('#guess-form').matches('[aria-busy=true]')",arg=expected_count)
                self.assertEqual(len(guess_posts),before_posts+1)

            # Resposta antiga chega depois da nova, com dados reais da API.
            page.evaluate("""() => {
              window.historyOriginalFetch = window.fetch;
              let first = true;
              window.fetch = (url, init) => {
                if (String(url).includes('/game/history/players/search/') && first) {
                  first = false;
                  return window.historyOriginalFetch(url, {...init, signal: undefined})
                    .then(response => new Promise(resolve => setTimeout(() => resolve(response), 1000)));
                }
                return window.historyOriginalFetch(url, init);
              };
            }""")
            page.locator("#player-search").fill(self.wrong[0].nick)
            page.wait_for_timeout(400)
            page.locator("#player-search").fill(self.wrong[1].nick)
            page.locator("#suggestions strong").filter(has_text=self.wrong[1].nick).wait_for()
            page.wait_for_timeout(1200)
            self.assertIn(self.wrong[1].nick,page.locator("#suggestions").inner_text())
            self.assertNotIn(self.wrong[0].nick,page.locator("#suggestions").inner_text())
            page.evaluate("() => { window.fetch = window.historyOriginalFetch; delete window.historyOriginalFetch; }")

            # Sem resultados e renderização por texto, sem interpretar HTML.
            page.locator("#player-search").fill("zzznickinexistentezzz")
            page.get_by_text("Nenhum jogador encontrado.",exact=True).wait_for()
            choose_and_send(self.wrong[0],1)
            self.assertEqual(page.locator(".history-guess.incorrect").count(),1)
            self.assertEqual(page.locator(".history-guess .identity strong").inner_text(),self.wrong[0].nick)
            self.assertNotIn("Incorreta",page.locator(".history-guess .identity").inner_text())
            for i,p in enumerate(self.wrong[1:5],2):
                choose_and_send(p,i)
            page.wait_for_function("Math.abs(document.querySelector('.history-hints').getBoundingClientRect().top - 24) < 2")
            self.assertFalse(page.locator("#nationalities-button").is_disabled())
            self.assertFalse(page.locator("#nationalities-value").is_visible())
            collapsed_height = page.locator("#nationalities-card").bounding_box()["height"]
            other_height = page.locator("#roles-card").bounding_box()["height"]
            page.locator("#nationalities-button").click()
            page.locator("#nationalities-value").wait_for(state="visible")
            self.assertEqual(page.locator("#nationalities-card #nationalities-value").count(), 1)
            self.assertGreater(page.locator("#nationalities-card").bounding_box()["height"], collapsed_height)
            self.assertAlmostEqual(page.locator("#roles-card").bounding_box()["height"], other_height, delta=1)
            self.assertFalse(page.locator("#nationalities-button").is_disabled())
            self.assertEqual(page.locator("#nationalities-button").get_attribute("aria-expanded"), "true")
            self.assertEqual(page.locator(".hint-flag").count(),len(self.secret.nationalities))
            page.wait_for_function("[...document.querySelectorAll('.hint-flag')].every(i=>i.complete && i.naturalWidth > 0)")
            page.locator("#nationalities-button").click()
            self.assertFalse(page.locator("#nationalities-value").is_visible())
            self.assertEqual(page.locator("#nationalities-button").get_attribute("aria-expanded"), "false")
            page.locator("#nationalities-button").press("Enter")
            page.locator("#nationalities-value").wait_for(state="visible")
            self.assertEqual(len(hint_posts), 1)
            page.reload()
            page.wait_for_function("document.querySelector('#player-search').disabled === false")
            self.assertFalse(page.locator("#nationalities-value").is_visible())
            self.assertEqual(page.locator("#nationalities-button").get_attribute("aria-expanded"), "false")
            page.locator("#nationalities-button").click()
            page.locator("#nationalities-value").wait_for(state="visible")
            self.assertEqual(len(hint_posts), 1)
            self.assertEqual(page.locator(".history-guess").count(),5)
            page.locator("#nationalities-button").click()
            for i,p in enumerate(self.wrong[5:],6):
                choose_and_send(p,i)
                self.assertFalse(page.locator("#nationalities-value").is_visible())
            page.wait_for_function("Math.abs(document.querySelector('.history-hints').getBoundingClientRect().top - 24) < 2")
            self.assertFalse(page.locator("#roles-button").is_disabled())
            self.assertFalse(page.locator("#roles-value").is_visible())
            page.locator("#roles-button").click()
            page.locator("#roles-value").wait_for(state="visible")
            self.assertEqual(page.locator("#roles-card #roles-value").count(), 1)
            self.assertEqual(page.locator("#roles-value > span").last.inner_text(), " · ".join({"rifle": "Rifle", "awp": "AWP", "igl": "IGL"}[role] for role in self.expected_roles) or "Não informada")
            page.locator("#roles-button").click()
            self.assertFalse(page.locator("#roles-value").is_visible())
            page.locator("#roles-button").press("Space")
            page.locator("#roles-value").wait_for(state="visible")
            page.locator("#nationalities-button").click()
            page.locator("#nationalities-value").wait_for(state="visible")
            self.assertEqual(len(hint_posts), 2)
            page.locator(".history-hints").screenshot(path="/tmp/csguess-history-hints-desktop.png")
            page.set_viewport_size({"width":375,"height":900})
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"))
            page.locator(".history-hints").screenshot(path="/tmp/csguess-history-hints-mobile.png")
            page.set_viewport_size({"width":1280,"height":1100})
            choose_and_send(self.secret,11)
            page.locator("#victory").wait_for(state="visible")
            self.assertTrue(page.locator("#player-search").is_disabled())
            self.assertEqual(page.locator(".history-guess.correct").count(),1)
            self.assertEqual(page.locator(".history-guess .identity strong").first.inner_text(),self.secret.nick)
            page.reload()
            page.locator("#victory").wait_for(state="visible")
            self.assertFalse(page.locator("#nationalities-value").is_visible())
            self.assertFalse(page.locator("#roles-value").is_visible())
            self.assertEqual(page.locator(".history-guess").count(),11)
            page.screenshot(path="/tmp/csguess-history-victory.png",full_page=True)

            # O relógio avança e o back-end de teste passa ao dia seguinte; nenhum
            # conteúdo da API é inventado e nenhuma tentativa antiga é reenviada.
            rollover = context.request.get(self.live_server_url+"/game/history/").json()["next_rollover"]
            page.clock.install()
            jump = page.evaluate("deadline => Date.parse(deadline)-Date.now()+2500",rollover)
            old_posts = []
            page.on("request",lambda request: old_posts.append(request.url) if request.method=="POST" else None)
            with patch("game.services.timezone.now",return_value=datetime.combine(self.next_day,datetime.min.time(),tzinfo=timezone.utc)+timedelta(hours=4)):
                page.clock.fast_forward(jump)
                day_label = self.next_day.strftime("%d/%m/%Y")
                page.wait_for_function("day => document.querySelector('#challenge-label').textContent.includes(day) && !document.querySelector('#player-search').disabled",arg=day_label)
                self.assertEqual(page.locator(".history-guess").count(),0)
                self.assertFalse(page.locator("#nationalities-value").is_visible())
                self.assertFalse(page.locator("#victory").is_visible())
                self.assertEqual(old_posts,[])
            page.clock.resume()

            # Falha de logo e erro inicial de conexão: rede simulada só no navegador.
            failure = browser.new_context(viewport={"width":375,"height":900})
            failure.route("**/*",lambda route: route.abort() if route.request.url in known_images else route.continue_())
            failed_page = failure.new_page()
            failed_page.goto(url)
            failed_page.wait_for_function("document.querySelector('#player-search').disabled === false")
            failed_page.wait_for_function("document.querySelectorAll('.history-team-logo').length === 0")
            self.assertEqual(failed_page.locator(".team-placeholder").count(),len(self.expected))
            failure.route("**/game/history/",lambda route: route.abort())
            failed_page.reload()
            failed_page.locator("#retry-load").wait_for(state="visible")
            failure.unroute("**/game/history/")
            failed_page.locator("#retry-load").click()
            failed_page.wait_for_function("document.querySelector('#player-search').disabled === false")
            self.assertEqual(failed_page.locator(".passage").count(),len(self.expected))
            failure.close()
            for label,path in (("Clássico","/"),("Logo","/logo/"),("Histórico","/history/")):
                page.get_by_role("link",name=label,exact=True).click()
                page.wait_for_url(self.live_server_url+path)
                self.assertEqual(page.locator(".modes [aria-current=page]").text_content().strip(),label)
            self.assertEqual(errors,[])
            browser.close()
