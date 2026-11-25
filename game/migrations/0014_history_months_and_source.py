from django.db import migrations, models


LEGACY_SOURCE = "legacy:csguess:player-team-history"


def convert_history(apps, schema_editor):
    History = apps.get_model("game", "PlayerTeamHistory")
    histories = History.objects.using(schema_editor.connection.alias)
    # Não classificar como atual nem inventar fim para uma passagem antiga ambígua.
    invalid = list(histories.filter(is_current=False, end_date__isnull=True)
                   .values_list("pk", flat=True)[:20])
    if invalid:
        raise ValueError(
            "Históricos encerrados sem data de fim; corrija a origem antes de migrar. "
            f"IDs (até 20): {invalid}"
        )
    fields = ["start_year", "start_month", "end_year", "end_month",
              "source", "source_entry_id", "condition_original"]
    batch = []
    for history in histories.order_by("pk").iterator(chunk_size=1000):
        if (history.is_current and history.end_date is not None
                or history.end_date is not None and history.end_date < history.start_date):
            raise ValueError(f"Período inconsistente no histórico {history.pk}; migração cancelada.")
        history.start_year, history.start_month = history.start_date.year, history.start_date.month
        if history.end_date is not None:
            history.end_year, history.end_month = history.end_date.year, history.end_date.month
        # A tabela anterior não guarda identidade da passagem na fonte. O PK local
        # é estável, mas NÃO representa ID da Liquipedia; o futuro importador fará a correspondência.
        history.source = LEGACY_SOURCE
        history.source_entry_id = str(history.pk)
        if isinstance(history.condition_original, str) and not history.condition_original.strip():
            history.condition_original = None
        batch.append(history)
        if len(batch) == 1000:
            histories.bulk_update(batch, fields)
            batch = []
    if batch:
        histories.bulk_update(batch, fields)


class Migration(migrations.Migration):
    dependencies = [("game", "0013_player_team_history")]

    operations = [
        migrations.AddField("playerteamhistory", "start_year", models.PositiveSmallIntegerField(null=True)),
        migrations.AddField("playerteamhistory", "start_month", models.PositiveSmallIntegerField(null=True)),
        migrations.AddField("playerteamhistory", "end_year", models.PositiveSmallIntegerField(null=True, blank=True)),
        migrations.AddField("playerteamhistory", "end_month", models.PositiveSmallIntegerField(null=True, blank=True)),
        migrations.AddField("playerteamhistory", "source", models.CharField(max_length=150, null=True)),
        migrations.AddField("playerteamhistory", "source_entry_id", models.TextField(null=True)),
        migrations.RunPython(convert_history, migrations.RunPython.noop),
    ]
