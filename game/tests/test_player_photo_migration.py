from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


class PlayerPhotoMigrationTests(TransactionTestCase):
    def migrate_to(self, name):
        executor = MigrationExecutor(connection)
        target = [("game", name)]
        executor.migrate(target)
        return executor.loader.project_state(target).apps

    def test_moves_reference_preserving_bytes_urls_and_pending_photos(self):
        old = self.migrate_to("0017_playerphoto")
        self.addCleanup(self.migrate_to, "0018_player_photo_reference")
        Player = old.get_model("game", "Player")
        Photo = old.get_model("game", "PlayerPhoto")
        first = Player.objects.create(pk=21, nick="A", name="A", source="test", source_id="a",
                                      is_major_winner=False, photo_url="https://example.com/a.webp")
        pending = Player.objects.create(pk=45, nick="B", name="B", source="test", source_id="b",
                                        is_major_winner=False, photo_url="https://example.com/b.webp")
        Photo.objects.create(player_id=first.pk, image=b"preserved-bytes", source_url=first.photo_url,
                             sha256="same-sha", width=20, height=10)
        current = self.migrate_to("0018_player_photo_reference")
        Player = current.get_model("game", "Player")
        Photo = current.get_model("game", "PlayerPhoto")
        self.assertNotIn("photo_url", {field.name for field in Player._meta.fields})
        self.assertEqual(Player.objects.get(pk=21).photo_id, 21)
        photo = Photo.objects.get(pk=21)
        self.assertEqual((bytes(photo.image), photo.source_url, photo.sha256),
                         (b"preserved-bytes", "https://example.com/a.webp", "same-sha"))
        self.assertEqual(Player.objects.get(pk=45).photo_id, 45)
        self.assertIsNone(Photo.objects.get(pk=45).image)
        self.assertEqual(Photo.objects.get(pk=45).source_url, "https://example.com/b.webp")
        new = Photo.objects.create(source_url="https://example.com/c.webp")
        self.assertGreater(new.pk, 45)
