import django.db.models.deletion
from django.core.management.color import no_style
from django.db import migrations, models
from django.db.migrations.exceptions import IrreversibleError


def link_photos(apps, schema_editor):
    Player = apps.get_model("game", "Player")
    Photo = apps.get_model("game", "PlayerPhoto")
    alias = schema_editor.connection.alias
    # Confere tudo antes de remover a coluna de origem do jogador.
    for player in Player.objects.using(alias).all().iterator():
        photo = Photo.objects.using(alias).filter(player_id=player.pk).defer("image").first()
        if photo and player.photo_url and photo.source_url != player.photo_url:
            raise RuntimeError(f"URLs de foto divergentes para jogador {player.pk}; corrija antes de migrar.")
    for player in Player.objects.using(alias).all().iterator():
        photo = Photo.objects.using(alias).filter(player_id=player.pk).defer("image").first()
        if photo is None and player.photo_url:
            photo = Photo.objects.using(alias).create(player_id=player.pk, source_url=player.photo_url)
        if photo:
            Player.objects.using(alias).filter(pk=player.pk).update(photo_id=photo.pk)


def reset_sequence(apps, schema_editor):
    Photo = apps.get_model("game", "PlayerPhoto")
    for sql in schema_editor.connection.ops.sequence_reset_sql(no_style(), [Photo]):
        schema_editor.execute(sql)


def check_empty_for_reverse(apps, schema_editor):
    alias = schema_editor.connection.alias
    if (apps.get_model("game", "Player").objects.using(alias).exists()
            or apps.get_model("game", "PlayerPhoto").objects.using(alias).exists()):
        raise IrreversibleError("Com jogadores ou fotos existentes, restaure o backup para reverter a relação.")


class Migration(migrations.Migration):
    dependencies = [("game", "0017_playerphoto")]
    operations = [
        migrations.AlterField(model_name="playerphoto", name="image", field=models.BinaryField("foto WebP", null=True, blank=True)),
        migrations.AlterField(model_name="playerphoto", name="sha256", field=models.CharField(max_length=64, blank=True)),
        migrations.AlterField(model_name="playerphoto", name="width", field=models.PositiveSmallIntegerField(null=True, blank=True)),
        migrations.AlterField(model_name="playerphoto", name="height", field=models.PositiveSmallIntegerField(null=True, blank=True)),
        migrations.AddField(model_name="player", name="photo", field=models.OneToOneField(
            "game.playerphoto", verbose_name="foto", null=True, blank=True,
            on_delete=django.db.models.deletion.PROTECT, related_name="owner")),
        # Sem reversão automática: a relação nova pode conter IDs independentes.
        migrations.RunPython(link_photos, migrations.RunPython.noop),
        migrations.RemoveField(model_name="player", name="photo_url"),
        migrations.RenameField(model_name="playerphoto", old_name="player", new_name="id"),
        migrations.AlterField(model_name="playerphoto", name="id", field=models.BigAutoField(
            auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
        migrations.RunPython(reset_sequence, migrations.RunPython.noop),
        migrations.RunPython(migrations.RunPython.noop, check_empty_for_reverse),
    ]
