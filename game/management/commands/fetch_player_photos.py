"""Baixa as fotos já cadastradas e preserva uma cópia no PostgreSQL local."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils import timezone

from game.models import Player, PlayerPhoto
from game.player_photos import download_photo
from .import_players import atomic_report


class Command(BaseCommand):
    help = "Preserva fotos no banco local; padrão dry-run, sem substituir cópias existentes."

    def add_arguments(self, parser):
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument("--dry-run", action="store_true")
        mode.add_argument("--apply", action="store_true")
        parser.add_argument("--report", type=Path, required=True)
        parser.add_argument("--cache-dir", type=Path, default=settings.BASE_DIR / ".cache" / "player_photos")
        parser.add_argument("--delay", type=float, default=0.5)

    def handle(self, *args, **options):
        db = connection.settings_dict
        if (connection.vendor != "postgresql" or db["HOST"] not in ("127.0.0.1", "localhost", "db")
                or not (db["NAME"] == "csguess" or db["NAME"].startswith("test_"))):
            raise CommandError("Execute somente no banco local. Para o Neon, exporte e importe as fixtures.")
        if options["delay"] < 0:
            raise CommandError("--delay deve ser maior ou igual a zero.")
        rows = list(Player.objects.order_by("pk").values("id", "nick", "photo_id", "photo__source_url"))
        for row in rows:
            row["source_url"] = row.pop("photo__source_url") or ""
        existing = set(PlayerPhoto.objects.filter(image__isnull=False).exclude(image=b"").values_list("pk", flat=True))
        report = {"executed_at": timezone.now().isoformat(), "dry_run": not options["apply"], "players": []}

        def fetch(url):
            try:
                return download_photo(url, options["cache_dir"]), None
            except Exception as exc:
                return None, str(exc)
            finally:
                time.sleep(options["delay"])

        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = {url: pool.submit(fetch, url) for url in dict.fromkeys(
                row["source_url"] for row in rows if row["photo_id"] not in existing and row["source_url"]
            )}
            for index, row in enumerate(rows, 1):
                item = {**row, "status": "pendente"}
                report["players"].append(item)
                if row["photo_id"] in existing:
                    item["status"] = "já armazenada"
                elif not row["source_url"]:
                    item["reason"] = "Jogador sem URL cadastrada."
                else:
                    image, error = jobs[row["source_url"]].result()
                    if error:
                        item["reason"] = error
                    else:
                        item.update(status="previsto", sha256=image["sha256"], bytes=len(image["image"]),
                                    width=image["width"], height=image["height"])
                        if options["apply"]:
                            with transaction.atomic():
                                player = Player.objects.select_for_update().get(pk=row["id"])
                                if player.photo_id != row["photo_id"]:
                                    item.update(status="pendente", reason="Referência da foto alterada durante o download.")
                                else:
                                    photo = PlayerPhoto.objects.select_for_update().get(pk=player.photo_id)
                                    if photo.source_url != row["source_url"]:
                                        item.update(status="pendente", reason="URL da foto alterada durante o download.")
                                    elif photo.image:
                                        item["status"] = "já armazenada"
                                    else:
                                        for field, value in image.items():
                                            setattr(photo, field, value)
                                        photo.save(update_fields=list(image))
                                        item["status"] = "armazenada"
                if index % 20 == 0 or index == len(rows):
                    self.stdout.write(f"Fotos verificadas: {index}/{len(rows)}", ending="\n")
                    self.stdout.flush()
        report["counts"] = {s: sum(row["status"] == s for row in report["players"])
                            for s in ("previsto", "armazenada", "já armazenada", "pendente")}
        report["total_bytes"] = sum(row.get("bytes", 0) for row in report["players"])
        atomic_report(options["report"], report)
        self.stdout.write(str(report["counts"]))
