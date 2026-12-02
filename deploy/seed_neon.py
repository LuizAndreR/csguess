"""Carga inicial das fixtures revisadas em um banco Neon vazio."""
import argparse
import getpass
import hashlib
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def validate_url(url):
    from django.core.exceptions import ImproperlyConfigured
    from config.database import database_config
    if not url:
        raise ValueError("Informe a URL direta do Neon.")
    try:
        config = database_config({"DATABASE_URL": url, "RENDER": "true"})
    except ImproperlyConfigured:
        raise ValueError("Cole somente a URL PostgreSQL completa do Neon, com SSL, sem o comando psql.") from None
    host = config["HOST"].lower()
    if not host.endswith(".neon.tech") or "," in host or config["OPTIONS"].get("hostaddr"):
        raise ValueError("O destino precisa ser um banco Neon.")
    if "-pooler" in host.split(".")[0]:
        raise ValueError("Desligue Connection pooling e copie a conexão direta.")
    return config


def read_fixtures(root):
    from game.management.commands.export_game_data import TABLES
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("schema_version") != 1 or manifest.get("format") != "django-fixtures":
        raise ValueError("Manifesto de dados incompatível.")
    entries = manifest.get("tables", [])
    if len(entries) != len(TABLES):
        raise ValueError("O manifesto deve conter exatamente as quatro tabelas de cadastro.")
    files, expected = [], {}
    for entry, (model, folder) in zip(entries, TABLES):
        relative = f"{folder}/data.json"
        if (entry.get("model") != model._meta.label_lower or entry.get("table") != model._meta.db_table
                or entry.get("file") != relative):
            raise ValueError("Tabela, caminho ou ordem de importação inválida no manifesto.")
        path = root / relative
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != entry.get("sha256"):
            raise ValueError(f"Integridade inválida em {relative}. Não importe arquivos modificados sem atualizar o manifesto.")
        records = json.loads(raw)
        if not isinstance(records, list) or len(records) != entry.get("count"):
            raise ValueError(f"Contagem divergente em {relative}.")
        ids = set()
        for record in records:
            if (not isinstance(record, dict) or record.get("model") != model._meta.label_lower
                    or type(record.get("pk")) is not int or record["pk"] <= 0
                    or record["pk"] in ids or not isinstance(record.get("fields"), dict)):
                raise ValueError(f"Registro incompatível em {relative}.")
            ids.add(record["pk"])
        files.append(path)
        expected[model._meta.label_lower] = len(records)
    return files, expected


def check_empty():
    from django.db import connection
    from game.management.commands.export_game_data import TABLES
    existing = set(connection.introspection.table_names())
    for model, _ in TABLES:
        if model._meta.db_table in existing and model.objects.exists():
            raise ValueError("O banco já contém cadastros. A carga inicial foi interrompida sem sobrescrever os dados.")


def seed(root, apply=False):
    from django.core.management import call_command
    from django.db import connection, transaction
    from django.db.migrations.executor import MigrationExecutor
    from game.management.commands.export_game_data import TABLES

    files, expected = read_fixtures(root)
    connection.ensure_connection()
    if connection.vendor != "postgresql":
        raise ValueError("A carga inicial exige PostgreSQL.")
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION READ ONLY")
        check_empty()
        executor = MigrationExecutor(connection)
        pending = executor.migration_plan(executor.loader.graph.leaf_nodes())
    for label, count in expected.items():
        print(f"{label}: {count} registros")
    print(f"Migrations pendentes: {len(pending)}")
    if not apply:
        print("Dry-run concluído: arquivos íntegros, banco vazio; nenhuma alteração realizada.")
        return expected

    # As migrations têm suas próprias transações; a carga dos quatro arquivos é atômica.
    call_command("migrate", interactive=False)
    with transaction.atomic():
        with connection.cursor() as cursor:
            tables = ", ".join(connection.ops.quote_name(model._meta.db_table) for model, _ in TABLES)
            cursor.execute(f"LOCK TABLE {tables} IN SHARE ROW EXCLUSIVE MODE")
        check_empty()
        call_command("loaddata", *map(str, files), verbosity=0)
        counts = {model._meta.label_lower: model.objects.count() for model, _ in TABLES}
        if counts != expected:
            raise ValueError("Contagens divergentes; carga de dados revertida.")
        from game.models import PlayerPhoto
        for photo in PlayerPhoto.objects.all().iterator():
            if photo.image and hashlib.sha256(bytes(photo.image)).hexdigest() != photo.sha256:
                raise ValueError("Imagem com integridade divergente; carga de dados revertida.")
    print("Importação concluída e contagens conferidas. Os quatro arquivos foram carregados juntos.")
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Valida a carga sem alterar o banco (padrão).")
    mode.add_argument("--apply", action="store_true", help="Aplica migrations e importa em um banco vazio.")
    options = parser.parse_args()
    try:
        url = getpass.getpass("Cole a URL DIRETA do Neon e pressione Enter: ").strip()
        config = validate_url(url)
        os.environ["DATABASE_URL"] = url
        os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings"
        import django
        django.setup()
        print(f"Destino: {config['HOST']} / {config['NAME']}")
        seed(ROOT / "data", apply=options.apply)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("Operação cancelada.", file=sys.stderr)
        return 1
    except Exception as exc:
        # Não imprime mensagens do driver que possam conter a conexão informada.
        print(f"Não foi possível concluir ({type(exc).__name__}). Confira a conexão e a disponibilidade do Neon.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
