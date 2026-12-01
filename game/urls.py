from django.urls import path

from . import history_views, logo_views, player_photos, views

app_name = "game"
urlpatterns = [
    path("health/", views.health, name="health"),

    # Páginas HTML.
    path("", views.home, name="home"),
    path("classic/", views.home, name="classic-page"),
    path("logo/", logo_views.page, name="logo-page"),
    path("history/", history_views.page, name="history-page"),

    # Rotas JSON consumidas pelo JavaScript da tela.
    path("game/classic/", views.classic, name="classic"),
    path("game/classic/guesses/", views.guesses, name="guesses"),
    path("game/classic/players/<int:player_id>/team-logo/", views.classic_team_logo, name="classic-team-logo"),
    path("game/players/search/", views.player_search, name="player-search"),
    path("game/players/<int:player_id>/photo/", player_photos.serve_photo, name="player-photo"),

    # Modo Logo.
    path("game/logo/", logo_views.state, name="logo"),
    path("game/logo/image/", logo_views.image, name="logo-image"),
    path("game/logo/guesses/", logo_views.guesses, name="logo-guesses"),
    path("game/teams/search/", logo_views.team_search, name="team-search"),
    path("game/teams/<int:team_id>/logo/", logo_views.team_logo, name="team-logo"),
    # Histórico: sem página HTML nesta etapa.
    path("game/history/", history_views.state, name="history"),
    path("game/history/players/search/", history_views.player_search, name="history-player-search"),
    path("game/history/guesses/", history_views.guesses, name="history-guesses"),
    path("game/history/hints/", history_views.reveal_hint, name="history-hints"),
]
