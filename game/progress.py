"""Progresso dos modos em cookies assinados separados no navegador."""
from django.core import signing

COOKIE_NAME = "csguess_classic_progress"
COOKIE_SALT = "game.classic.progress.v1"
COOKIE_MAX_AGE = 14 * 24 * 60 * 60


def _read_data(request, challenge, cookie, salt):
    value = request.COOKIES.get(cookie)
    if not value:
        return None

    try:
        progress = signing.loads(value, salt=salt, max_age=COOKIE_MAX_AGE)
    except (signing.BadSignature, ValueError, TypeError):
        return None

    if not isinstance(progress, dict) or progress.get("challenge") != str(challenge.public_id):
        return None

    players = progress.get("players")
    if not isinstance(players, list) or any(type(player_id) is not int for player_id in players):
        return None
    if len(players) != len(set(players)):
        return None

    return progress


def read_progress(request, challenge, cookie=COOKIE_NAME, salt=COOKIE_SALT):
    data = _read_data(request, challenge, cookie, salt)
    return data["players"] if data is not None else None


def read_revealed_hints(request, challenge, cookie, salt):
    data = _read_data(request, challenge, cookie, salt)
    hints = data.get("revealed_hints", []) if data else []
    # Aceitar a chave antiga preserva a nacionalidade já revelada nos cookies existentes.
    return hints if isinstance(hints, list) and all(h in ("nationalities", "roles", "current_team") for h in hints) else []


def write_progress(response, request, challenge, players, cookie=COOKIE_NAME, salt=COOKIE_SALT, revealed_hints=None):
    # O cookie contém apenas o desafio público e os IDs já tentados, nunca a resposta.
    data = {"challenge": str(challenge.public_id), "players": players}
    if revealed_hints is not None:
        data["revealed_hints"] = revealed_hints
    value = signing.dumps(
        data,
        salt=salt,
        compress=True
    )
    response.set_cookie(
        cookie,
        value,
        max_age=COOKIE_MAX_AGE,
        httponly=True,
        secure=request.is_secure(),
        samesite="Lax"
    )
    return response
