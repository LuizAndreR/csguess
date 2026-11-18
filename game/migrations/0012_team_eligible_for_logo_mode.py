from django.db import migrations, models


def enable_existing_teams(apps, schema_editor):
    Team = apps.get_model("game", "Team")
    Team.objects.using(schema_editor.connection.alias).update(eligible_for_logo_mode=True)


class Migration(migrations.Migration):
    dependencies = [("game", "0011_teamchallenge")]

    operations = [
        migrations.AddField(
            model_name="team",
            name="eligible_for_logo_mode",
            field=models.BooleanField(default=False, verbose_name="participa do modo de logos"),
        ),
        migrations.RunPython(enable_existing_teams, migrations.RunPython.noop),
    ]
