from types import SimpleNamespace
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings

from config.database import database_config
from .. import views, logo_views
from ..services import NoEligiblePlayers
from ..logo import NoEligibleTeams


class DatabaseConfigTests(SimpleTestCase):
    def test_local_settings_still_work_without_database_url(self):
        config = database_config({'POSTGRES_USER': 'local', 'POSTGRES_PASSWORD': 'local',
                                  'DB_HOST': 'db', 'DB_PORT': '5432'})
        self.assertEqual((config['HOST'], config['PORT'], config['NAME']), ('db', '5432', 'csguess'))

    def test_neon_url_preserves_encoding_and_ssl_options(self):
        config = database_config({'DATABASE_URL':
            'postgresql://user:p%40ss%2Fword@ep-example-pooler.neon.tech/neondb?sslmode=verify-full&channel_binding=require'})
        self.assertEqual(config['PASSWORD'], 'p@ss/word')
        self.assertEqual(config['OPTIONS']['sslmode'], 'verify-full')
        self.assertEqual(config['OPTIONS']['channel_binding'], 'require')
        self.assertTrue(config['DISABLE_SERVER_SIDE_CURSORS'])
        self.assertTrue(config['CONN_HEALTH_CHECKS'])

    def test_url_defaults_to_ssl_and_render_rejects_disabled_ssl(self):
        url = 'postgresql://user:password@ep-example.neon.tech/neondb'
        self.assertEqual(database_config({'DATABASE_URL': url})['OPTIONS']['sslmode'], 'require')
        with self.assertRaises(ImproperlyConfigured):
            database_config({'DATABASE_URL': url+'?sslmode=disable', 'RENDER': 'true'})

    def test_invalid_url_error_does_not_include_credentials(self):
        for url in ('sqlite:///private-password', 'postgresql://user:private-password@host/db?unknown=bad'):
            with self.assertRaises(ImproperlyConfigured) as raised:
                database_config({'DATABASE_URL': url})
            self.assertNotIn('private-password', str(raised.exception))


class OnDemandChallengeTests(SimpleTestCase):
    def check_modes(self, enabled, failure=False, existing=False):
        for module, model, ensure, error in (
            (views, 'DailyChallenge', 'ensure_daily_challenge', NoEligiblePlayers),
            (logo_views, 'TeamChallenge', 'ensure_logo_challenge', NoEligibleTeams),
        ):
            challenge = SimpleNamespace(public_id='example')
            with self.subTest(mode=module.__name__), override_settings(GENERATE_CHALLENGES_ON_DEMAND=enabled), \
                    patch.object(getattr(module, model), 'objects') as objects, \
                    patch.object(module, ensure) as generate:
                objects.filter.return_value.first.return_value = challenge if existing else None
                objects.select_related.return_value.filter.return_value.first.return_value = challenge if existing else None
                generate.return_value = challenge
                if failure:
                    generate.side_effect = error('Sem candidatos')
                if existing or (enabled and not failure):
                    self.assertIs(module.current_challenge(), challenge)
                else:
                    with self.assertRaises(views.APIError) as raised:
                        module.current_challenge()
                    self.assertEqual(raised.exception.status, 503)
                if enabled and not existing:
                    generate.assert_called_once_with()
                else:
                    generate.assert_not_called()

    def test_creates_missing_challenges_when_enabled(self):
        self.check_modes(True)

    def test_does_not_create_when_disabled(self):
        self.check_modes(False)

    def test_preserves_existing_challenges(self):
        self.check_modes(True, existing=True)

    def test_empty_database_returns_503(self):
        self.check_modes(True, failure=True)
