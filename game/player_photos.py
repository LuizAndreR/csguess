"""Cópias das fotos no PostgreSQL; a URL da origem permanece no cadastro."""
import hashlib
from io import BytesIO
from pathlib import Path
import urllib.request
from urllib.parse import urlsplit

from django.http import Http404, HttpResponse
from django.db.models.functions import Length
from django.urls import reverse
from django.utils.cache import get_conditional_response

from .models import PlayerPhoto

MAX_BYTES = 15 * 1024 * 1024
MAX_SIDE = 512


def photo_url(player_id):
    return reverse("game:player-photo", args=[player_id])


def stored_player_data(data):
    return {**data, "photo_url": photo_url(data["id"]) if data.get("photo_url") else ""}


def download_photo(url, cache_dir):
    from PIL import Image, ImageOps
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("A foto deve ter uma URL HTTPS pública sem credenciais.")
    cache_dir = Path(cache_dir)
    path = cache_dir / (hashlib.sha256(url.encode()).hexdigest() + ".webp")
    if path.exists():
        data = path.read_bytes()
    else:
        request = urllib.request.Request(url, headers={"User-Agent": "csguess-dev-script/0.1 (personal project)"})
        with urllib.request.urlopen(request, timeout=25) as response:
            if response.status != 200:
                raise ValueError(f"HTTP {response.status}")
            original = response.read(MAX_BYTES + 1)
        if not original or len(original) > MAX_BYTES:
            raise ValueError("Foto vazia ou maior que 15 MB.")
        with Image.open(BytesIO(original)) as source:
            source.verify()
        with Image.open(BytesIO(original)) as source:
            source.load()
            image = ImageOps.exif_transpose(source).convert("RGBA")
            image.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
            output = BytesIO()
            image.save(output, "WEBP", quality=90, method=6)
            data = output.getvalue()
        cache_dir.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_bytes(data)
        temporary.replace(path)
    if not data or len(data) > MAX_BYTES:
        raise ValueError("Cache de foto inválido.")
    with Image.open(BytesIO(data)) as image:
        if image.format != "WEBP" or max(image.size) > MAX_SIDE:
            raise ValueError("Cache fora do formato ou dimensões permitidos.")
        width, height = image.size
        image.verify()
    return dict(image=data, sha256=hashlib.sha256(data).hexdigest(), width=width, height=height)


def serve_photo(request, player_id):
    if request.method not in ("GET", "HEAD"):
        return HttpResponse(status=405, headers={"Allow": "GET, HEAD"})
    photo = PlayerPhoto.objects.defer("image").annotate(image_size=Length("image")).filter(owner__pk=player_id).first()
    if photo is None or not photo.image_size:
        raise Http404("Foto ainda não armazenada.")
    etag = f'"{photo.sha256}"'
    response = get_conditional_response(request, etag=etag)
    if response is None:
        response = HttpResponse(b"" if request.method == "HEAD" else bytes(photo.image), content_type="image/webp")
        response["Content-Length"] = photo.image_size
    response["ETag"] = etag
    response["Cache-Control"] = "public, max-age=3600"
    response["X-Content-Type-Options"] = "nosniff"
    return response
