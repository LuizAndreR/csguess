"""Validação de imagens remotas antes de cadastrar uma URL de logo."""
from io import BytesIO
import hashlib
import urllib.request
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET

from PIL import Image

from .management.commands.fetch_team_logos import MAX_BYTES, USER_AGENT


def validate_logo_url(url):
    if urlsplit(url).scheme not in ("http", "https"):
        raise ValueError("URL de imagem deve usar HTTP(S).")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=30) as response:
        if not 200 <= response.status < 300:
            raise ValueError(f"HTTP {response.status}")
        data = response.read(MAX_BYTES + 1)
        result = {"http_status": response.status, "content_type": response.headers.get("Content-Type"), "resolved_url": response.geturl()}
    if not data or len(data) > MAX_BYTES:
        raise ValueError("Imagem vazia ou maior que o limite de download.")
    if data.lstrip().startswith(b"<"):
        upper = data.upper()
        if b"<!DOCTYPE" in upper or b"<!ENTITY" in upper:
            raise ValueError("SVG com declaração de entidades não é aceito.")
        root = ET.fromstring(data)
        if root.tag not in ("svg", "{http://www.w3.org/2000/svg}svg"):
            raise ValueError("Conteúdo não é SVG.")
        result["format"] = "SVG"
    else:
        with Image.open(BytesIO(data)) as image:
            result.update(format=image.format, width=image.width, height=image.height)
            image.verify()
        with Image.open(BytesIO(data)) as image:
            image.load()
    result["sha256"] = hashlib.sha256(data).hexdigest()
    return result
