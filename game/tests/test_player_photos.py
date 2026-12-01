import hashlib
from io import BytesIO, StringIO
import json
from pathlib import Path
import tempfile
from unittest.mock import patch

from django.core.management import call_command, CommandError
from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.test import SimpleTestCase, TestCase
from django.utils import timezone
from PIL import Image

from ..history import public_player
from ..management.commands.import_players import FIELDS
from ..models import Player, PlayerPhoto
from ..player_photos import download_photo, photo_url, stored_player_data
from ..services import player_snapshot
from .test_core import make_player


class PhotoDownloadTests(SimpleTestCase):
    @patch('game.player_photos.urllib.request.urlopen')
    def test_normalizes_photo_and_reuses_validated_cache(self, urlopen):
        source = BytesIO()
        Image.new('RGB', (1600, 900), 'red').save(source, 'JPEG')
        response = urlopen.return_value.__enter__.return_value
        response.status = 200
        response.read.return_value = source.getvalue()
        with tempfile.TemporaryDirectory() as temporary:
            first = download_photo('https://example.com/player.jpg', temporary)
            second = download_photo('https://example.com/player.jpg', temporary)
        self.assertEqual(first, second)
        self.assertEqual((first['width'], first['height']), (512, 288))
        self.assertEqual(hashlib.sha256(first['image']).hexdigest(), first['sha256'])
        with Image.open(BytesIO(first['image'])) as image:
            self.assertEqual(image.format, 'WEBP')
            self.assertEqual(dict(image.getexif()), {})
        urlopen.assert_called_once()

    @patch('game.player_photos.urllib.request.urlopen')
    def test_rejects_html_without_creating_cached_photo(self, urlopen):
        response = urlopen.return_value.__enter__.return_value
        response.status = 200
        response.read.return_value = b'<html>Access denied</html>'
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaises(OSError):
                download_photo('https://example.com/player.jpg', temporary)
            self.assertEqual(list(Path(temporary).iterdir()), [])


class PlayerPhotoTests(TestCase):
    def setUp(self):
        self.player = make_player(1, photo_url='https://example.com/player.jpg')
        output = BytesIO()
        Image.new('RGB', (20, 10), 'red').save(output, 'WEBP')
        image = output.getvalue()
        self.photo = dict(image=image, sha256=hashlib.sha256(image).hexdigest(), width=20, height=10)
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.report = Path(temporary.name) / 'report.json'

    def run_command(self, **options):
        call_command('fetch_player_photos', report=self.report, delay=0, stdout=StringIO(), **options)
        return json.loads(self.report.read_text())

    @patch('game.management.commands.fetch_player_photos.download_photo')
    def test_dry_run_apply_and_repeat_preserve_player_and_existing_image(self, download):
        download.return_value = self.photo
        before = Player.objects.values().get(pk=self.player.pk)
        self.assertEqual(self.run_command(dry_run=True)['counts']['previsto'], 1)
        self.assertFalse(PlayerPhoto.objects.filter(image__isnull=False).exists())
        self.assertEqual(self.run_command(apply=True)['counts']['armazenada'], 1)
        download.reset_mock()
        self.assertEqual(self.run_command(apply=True)['counts']['já armazenada'], 1)
        download.assert_not_called()
        self.assertEqual(bytes(PlayerPhoto.objects.get().image), self.photo['image'])
        self.assertEqual(Player.objects.values().get(pk=self.player.pk), before)

    @patch('game.management.commands.fetch_player_photos.ThreadPoolExecutor')
    def test_changed_source_does_not_attach_outdated_photo(self, pool):
        def change_source():
            PlayerPhoto.objects.filter(pk=self.player.photo_id).update(source_url='https://example.com/new.jpg')
            return self.photo, None
        pool.return_value.__enter__.return_value.submit.return_value.result.side_effect = change_source
        self.assertEqual(self.run_command(apply=True)['counts']['pendente'], 1)
        self.assertFalse(PlayerPhoto.objects.filter(image__isnull=False).exists())

    def test_image_is_served_from_database_with_conditional_cache(self):
        photo = PlayerPhoto.objects.create(pk=9001, source_url=self.player.photo.source_url, **self.photo)
        self.player.photo = photo
        self.player.save(update_fields=['photo'])
        url = photo_url(self.player.pk)
        with self.assertNumQueries(2):
            response = self.client.get(url)
        self.assertEqual(response.content, self.photo['image'])
        self.assertEqual(response['Content-Type'], 'image/webp')
        with self.assertNumQueries(1):
            cached = self.client.get(url, HTTP_IF_NONE_MATCH=response['ETag'])
        self.assertEqual(cached.status_code, 304)
        with self.assertNumQueries(1):
            head = self.client.head(url)
        self.assertEqual(head.status_code, 200)
        self.assertEqual(head.content, b'')
        self.assertEqual(head['Content-Length'], response['Content-Length'])
        self.assertEqual(self.client.post(url).status_code, 405)

    def test_public_urls_and_legacy_snapshots_use_own_endpoint_without_queries(self):
        with self.assertNumQueries(0):
            classic = player_snapshot(self.player)
            history = public_player(self.player)
            legacy = stored_player_data({'id': self.player.pk, 'photo_url': 'https://example.com/player.jpg'})
        for data in (classic, history, legacy):
            self.assertEqual(data['photo_url'], photo_url(self.player.pk))
        self.assertEqual(self.client.get(photo_url(self.player.pk)).status_code, 404)

    def test_photo_reference_is_unique_and_protected(self):
        other = make_player(2)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Player.objects.filter(pk=other.pk).update(photo_id=self.player.photo_id)
        with self.assertRaises(ProtectedError):
            self.player.photo.delete()
        self.assertNotIn('photo_url', {field.name for field in Player._meta.fields})

    def import_photo_url(self, url, dry_run=False):
        data = {field: getattr(self.player, field) for field in FIELDS
                if field not in ('photo_url', 'current_team', 'source_collected_at')}
        data.update(photo_url=url, current_team=self.player.current_team, source_collected_at=None)
        source = self.report.with_name('players.json')
        source.write_text(json.dumps({'schema_version': 2, 'exported_at': timezone.now().isoformat(), 'players': [data]}))
        call_command('import_players', str(source), dry_run=dry_run, report=self.report, stdout=StringIO())
        return json.loads(self.report.read_text())

    def test_importer_preserves_copies_and_stores_new_source_only_on_photo(self):
        old = self.player.photo
        for field, value in self.photo.items():
            setattr(old, field, value)
        old.save()
        self.assertEqual(self.import_photo_url(old.source_url)['unchanged'], 1)
        self.import_photo_url('https://example.com/new.jpg', dry_run=True)
        self.assertEqual(PlayerPhoto.objects.count(), 1)
        self.player.refresh_from_db()
        self.assertEqual(self.player.photo_id, old.pk)
        self.assertEqual(self.import_photo_url('https://example.com/new.jpg')['updated'], 1)
        self.player.refresh_from_db()
        self.assertNotEqual(self.player.photo_id, old.pk)
        self.assertEqual(self.player.photo.source_url, 'https://example.com/new.jpg')
        self.assertIsNone(self.player.photo.image)
        old.refresh_from_db()
        self.assertEqual(bytes(old.image), self.photo['image'])
        self.assertEqual(self.import_photo_url('https://example.com/new.jpg')['unchanged'], 1)
        self.assertEqual(PlayerPhoto.objects.count(), 2)

    def test_importer_rejects_invalid_source_without_changing_reference(self):
        with self.assertRaises(CommandError):
            self.import_photo_url('not-an-image-url')
        self.assertEqual(PlayerPhoto.objects.count(), 1)
