from django.contrib import admin

from .models import Player, PlayerPhoto, PlayerTeamHistory, Team


@admin.register(PlayerPhoto)
class PlayerPhotoAdmin(admin.ModelAdmin):
    list_display = ("id", "owner", "width", "height", "created_at")
    list_select_related = ("owner",)
    search_fields = ("source_url", "owner__nick")
    fields = readonly_fields = ("source_url", "sha256", "width", "height", "created_at")

    def get_queryset(self, request):
        return super().get_queryset(request).defer("image")

    def has_add_permission(self, request):
        return False


@admin.register(Player)
class PlayerAdmin(admin.ModelAdmin):
    list_display = ("nick", "name", "career_status", "team", "is_major_winner")
    search_fields = ("nick", "name", "team__name")
    list_filter = ("career_status", "is_major_winner")
    list_select_related = ("team",)
    autocomplete_fields = ("team", "photo")
    readonly_fields = ("source_collected_at", "created_at", "updated_at")
    fieldsets = (
        ("Identificação", {"fields": ("nick", "name", "nationalities", "photo")}),
        ("Carreira", {"fields": ("career_status", "team", "roles", "years_active", "is_major_winner")}),
        ("Origem", {"fields": ("source", "source_id", "source_url", "source_collected_at")}),
        ("Registro", {"fields": ("created_at", "updated_at")}),
    )


@admin.register(Team)
class TeamAdmin(admin.ModelAdmin):
    list_display = ("name", "photo_url", "eligible_for_logo_mode")
    list_filter = ("eligible_for_logo_mode",)
    list_editable = ("eligible_for_logo_mode",)
    search_fields = ("name",)


@admin.register(PlayerTeamHistory)
class PlayerTeamHistoryAdmin(admin.ModelAdmin):
    list_display = ("player", "team", "period", "is_current", "condition_original", "source")
    list_filter = ("is_current", "source")
    search_fields = ("player__nick", "team__name", "source_entry_id")
    list_select_related = ("player", "team")
    autocomplete_fields = ("player", "team")
    ordering = ("player_id", "start_year", "start_month", "pk")

    @admin.display(description="Período")
    def period(self, obj):
        return obj.period_display
