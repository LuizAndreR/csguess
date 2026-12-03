"""API do Histórico; apenas pistas de equipes são públicas antes do acerto."""
from datetime import date
import json

from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.csrf import ensure_csrf_cookie

from .history import (COOKIE_NAME, COOKIE_SALT, HINT_LIMITS, NoHistoryCandidates,
                      ensure_history_challenge, public_passage, public_player, valid_passages)
from .models import Player, PlayerTeamHistory
from .player_photos import stored_player_data
from .normalization import search_key
from .progress import read_progress, read_revealed_hints, write_progress
from .services import local_date, next_rollover
from .views import APIError, endpoint, parse_guess_body


@ensure_csrf_cookie
def page(request):
    return render(request, "game/history.html")


def current_challenge():
    try:
        return ensure_history_challenge()
    except NoHistoryCandidates as exc:
        raise APIError("challenge_unavailable", "O desafio Histórico ainda não está disponível.", 503) from exc


def progress(request, challenge):
    return read_progress(request, challenge, COOKIE_NAME, COOKIE_SALT)


def revealed(request, challenge):
    return read_revealed_hints(request, challenge, COOKIE_NAME, COOKIE_SALT)


def save(response, request, challenge, players, hints):
    return write_progress(response, request, challenge, players, COOKIE_NAME, COOKIE_SALT, hints)


def guess_result(player, challenge, number):
    return {"player": public_player(player), "number": number, "correct": player.pk == challenge.secret_player_id}


def hint_state(challenge, players, hints):
    errors = sum(pk != challenge.secret_player_id for pk in players)
    result = {}
    for key, limit in HINT_LIMITS.items():
        available = errors >= limit
        item = {"available": available, "revealed": available and key in hints,
                "attempts_remaining": max(0, limit - errors)}
        if item["revealed"]:
            # Desafios anteriores à dica de função não possuem roles no snapshot.
            item["value"] = (challenge.secret_player.roles
                             if key == "roles" and key not in challenge.secret_snapshot
                             else challenge.secret_snapshot[key])
        result[key] = item
    return result


def state_data(challenge, players, hints):
    solved = challenge.secret_player_id in players
    data = {"challenge_date": str(challenge.date), "challenge_id": str(challenge.public_id),
            "next_rollover": next_rollover(challenge.date), "attempts": len(players),
            "state": "completed" if solved else "in_progress", "hints": hint_state(challenge, players, hints)}
    if solved:
        data["victory"] = {"player": stored_player_data({k: challenge.secret_snapshot[k] for k in ("id", "nick", "name", "photo_url")}),
                           "attempts": len(players)}
    return data


@ensure_csrf_cookie
@endpoint("GET")
def state(request):
    challenge = current_challenge()
    players = progress(request, challenge)
    initialize = players is None
    players = players or []
    hints = revealed(request, challenge)
    known = Player.objects.in_bulk(players)
    data = state_data(challenge, players, hints)
    data["guesses"] = [guess_result(known[pk], challenge, n) for n, pk in enumerate(players, 1) if pk in known]
    data["history"] = [public_passage(p) for p in valid_passages(
        PlayerTeamHistory.objects.filter(player_id=challenge.secret_player_id))]
    response = JsonResponse(data)
    return save(response, request, challenge, [], []) if initialize else response


@endpoint("GET")
def player_search(request):
    query = request.GET.get("q", "")
    if len(query) > 100 or len(search_key(query)) < 2:
        raise APIError("invalid_query", "Informe entre 2 e 100 caracteres para buscar.")
    challenge = current_challenge()
    already = progress(request, challenge) or []
    key = search_key(query)
    results = []
    for player in Player.objects.exclude(pk__in=already):
        nick, name = search_key(player.nick), search_key(player.name)
        if key in nick or key in name:
            priority = 0 if key in (nick, name) else 1 if nick.startswith(key) else 2
            results.append(((priority, nick, name, player.pk), public_player(player)))
    results.sort(key=lambda r: r[0])
    return JsonResponse({"players": [r[1] for r in results[:10]]})


@endpoint("POST")
def guesses(request):
    player_id, submitted = parse_guess_body(request, "player_id", "invalid_player")
    challenge = current_challenge()
    if challenge.date != submitted:
        raise APIError("challenge_changed", "O dia mudou. Carregue o novo desafio.", 409)
    players = progress(request, challenge)
    if players is None:
        raise APIError("session_required", "Carregue /game/history/ antes de jogar.", 409)
    if challenge.secret_player_id in players:
        raise APIError("match_completed", "Esta partida já foi concluída.", 409)
    if player_id in players:
        raise APIError("duplicate_guess", "Este jogador já foi escolhido.", 409)
    player = Player.objects.filter(pk=player_id).first()
    if player is None:
        raise APIError("invalid_player", "Jogador não encontrado.")
    if challenge.date != local_date():
        raise APIError("challenge_changed", "O dia mudou. Carregue o novo desafio.", 409)
    players = players + [player_id]
    hints = revealed(request, challenge)
    data = {**guess_result(player, challenge, len(players)), **state_data(challenge, players, hints)}
    return save(JsonResponse(data, status=201), request, challenge, players, hints)


@endpoint("POST")
def reveal_hint(request):
    if request.content_type != "application/json":
        raise APIError("invalid_content_type", "Use Content-Type application/json.", 415)
    if len(request.body) > 4096:
        raise APIError("invalid_body", "Corpo da requisição muito grande.", 413)
    try:
        body = json.loads(request.body)
    except (ValueError, UnicodeDecodeError):
        raise APIError("invalid_json", "Envie um objeto JSON válido.")
    if not isinstance(body, dict) or set(body) != {"challenge_date", "hint"}:
        raise APIError("invalid_body", "Informe challenge_date e hint.")
    if not isinstance(body["hint"], str) or body["hint"] not in HINT_LIMITS:
        raise APIError("invalid_hint", "Dica inválida.")
    try:
        submitted = date.fromisoformat(body["challenge_date"])
        if submitted.isoformat() != body["challenge_date"]:
            raise ValueError
    except (TypeError, ValueError):
        raise APIError("invalid_date", "Use challenge_date no formato AAAA-MM-DD.")
    if submitted != local_date():
        raise APIError("challenge_changed", "O dia mudou. Carregue o novo desafio.", 409)
    challenge = current_challenge()
    if challenge.date != submitted:
        raise APIError("challenge_changed", "O dia mudou. Carregue o novo desafio.", 409)
    players = progress(request, challenge)
    if players is None:
        raise APIError("session_required", "Carregue /game/history/ antes de jogar.", 409)
    key = body["hint"]
    hints = revealed(request, challenge)
    if not hint_state(challenge, players, hints)[key]["available"]:
        raise APIError("hint_locked", "Dica ainda bloqueada.", 409)
    if challenge.date != local_date():
        raise APIError("challenge_changed", "O dia mudou. Carregue o novo desafio.", 409)
    hints = sorted(set(hints) | {key})
    return save(JsonResponse({"hints": hint_state(challenge, players, hints)}), request, challenge, players, hints)
