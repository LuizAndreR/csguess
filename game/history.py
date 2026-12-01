"""Desafio independente do Histórico; nenhum filtro ou bloqueio do Clássico."""
from datetime import timedelta
import logging
import re
import secrets

from django.core.exceptions import ValidationError
from django.db import connection, transaction

from .models import HistoryChallenge, Player, PlayerTeamHistory
from .services import local_date
from .player_photos import photo_url

logger = logging.getLogger(__name__)
CHALLENGE_LOCK = 731946218
COOKIE_NAME = "csguess_history_progress"
COOKIE_SALT = "game.history.progress.v1"
HINT_LIMITS = {"nationalities": 5, "current_team": 10}
ABBREVIATIONS = {"sk gaming": "SK", "luminosity": "LG", "luminosity gaming": "LG"}


class NoHistoryCandidates(Exception):
    pass


def team_abbreviation(team):
    registered = getattr(team, "abbreviation", None)
    if registered and registered.strip():
        return registered.strip()
    name = team.name.strip()
    if name.casefold() in ABBREVIATIONS:
        return ABBREVIATIONS[name.casefold()]
    words = re.findall(r"[^\W_]+", name, flags=re.UNICODE)
    return ("".join(word[0] for word in words)[:4] if len(words) > 1 else name[:3]).upper()


def valid_passages(queryset=None):
    queryset = PlayerTeamHistory.objects.all() if queryset is None else queryset
    for passage in queryset.select_related("team").order_by("start_year", "start_month", "pk"):
        try:
            passage.full_clean(exclude=["player", "team"], validate_unique=False, validate_constraints=False)
        except (ValidationError, TypeError, ValueError) as exc:
            logger.warning("Passagem inelegível: history_id=%s motivo=%s", passage.pk, exc)
            continue
        yield passage


def public_passage(passage):
    original = passage.condition_original
    key = original.strip().casefold() if original else ""
    return {
        "team": {"name": passage.team.name, "logo_url": passage.team.photo_url or None,
                 "abbreviation": team_abbreviation(passage.team)},
        "start_year": passage.start_year, "start_month": passage.start_month,
        "end_year": passage.end_year, "end_month": passage.end_month,
        "is_current": passage.is_current,
        "condition": {"inactive": "Banco", "loan": "Empréstimo"}.get(key, original or None),
    }


def public_player(player):
    return {"id": player.pk, "nick": player.nick, "name": " ".join(player.name.split()[:2]),
            "photo_url": photo_url(player.pk) if player.photo_id else ""}


@transaction.atomic
def ensure_history_challenge(date=None):
    day = date or local_date()

    if connection.vendor != "postgresql":
        raise RuntimeError("Sorteio exige PostgreSQL para serialização transacional")
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [CHALLENGE_LOCK])

    existing = HistoryChallenge.objects.filter(date=day).first()

    if existing:
        return existing
    
    blocked = set(HistoryChallenge.objects.filter(
        date__range=(day - timedelta(days=7), day - timedelta(days=1)),
    ).values_list("secret_player_id", flat=True))

    candidates = sorted({p.player_id for p in valid_passages()} - blocked)

    if not candidates:
        logger.error("Histórico indisponível em %s: nenhum jogador com passagem válida fora do bloqueio", day)
        raise NoHistoryCandidates("Nenhum jogador com histórico válido disponível fora do bloqueio de sete dias.")
    
    player = Player.objects.select_related("team").get(pk=secrets.choice(candidates))

    snapshot = {**public_player(player), "nationalities": player.nationalities, "current_team": player.current_team}

    return HistoryChallenge.objects.create(date=day, secret_player=player, secret_snapshot=snapshot)

