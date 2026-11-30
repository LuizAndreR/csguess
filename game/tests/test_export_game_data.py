import hashlib
from io import StringIO
import json
from pathlib import Path
import tempfile
from unittest.mock import patch

from django.conf import settings
from django.core.management import call_command, CommandError
from django.test import SimpleTestCase, TransactionTestCase

from ..management.commands.export_game_data import TABLES


class PublishedGameDataTests(TransactionTestCase):
    def test_fixtures_restore_relations_and_export_without_changes(self):
        root = settings.BASE_DIR / 'data'
        manifest = json.loads((root / 'manifest.json').read_text())
        paths = [root / entry['file'] for entry in manifest['tables']]
        for entry, path in zip(manifest['tables'], paths):
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), entry['sha256'])
            self.assertEqual(len(json.loads(path.read_text())), entry['count'])
        # Restauração real em banco de testes vazio; verifica também as FKs no PostgreSQL.
        call_command('loaddata', *map(str, paths), stdout=StringIO())
        before = {model._meta.label_lower: list(model.objects.order_by('pk').values())
                  for model, _ in TABLES}
        for entry, (model, _) in zip(manifest['tables'], TABLES):
            self.assertEqual(model.objects.count(), entry['count'])
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            for _ in range(2):
                call_command('export_game_data', output=output, stdout=StringIO())
                exported_manifest = json.loads((output / 'manifest.json').read_text())
                self.assertEqual(exported_manifest['tables'], manifest['tables'])
                for entry in manifest['tables']:
                    self.assertEqual((output / entry['file']).read_bytes(), (root / entry['file']).read_bytes())
        after = {model._meta.label_lower: list(model.objects.order_by('pk').values())
                 for model, _ in TABLES}
        self.assertEqual(before, after)


class ExportDestinationTests(SimpleTestCase):
    @patch('game.management.commands.export_game_data.connection')
    def test_rejects_remote_database(self, connection):
        connection.vendor = 'postgresql'
        connection.settings_dict = {'HOST': 'example.neon.tech', 'NAME': 'csguess'}
        with self.assertRaises(CommandError):
            call_command('export_game_data', stdout=StringIO())
        connection.cursor.assert_not_called()
