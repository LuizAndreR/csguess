import uuid

from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, MaxValueValidator
from django.db import models

from .normalization import NO_TEAM
from .validators import validate_nationalities, validate_roles


class Team(models.Model):
    name = models.CharField("nome", max_length=255, unique=True)
    photo_url = models.URLField("URL da foto", max_length=4096, blank=True)
    eligible_for_logo_mode = models.BooleanField(
        "participa do modo de logos",
        default=False,
    )

    class Meta:
        verbose_name = "equipe"
        verbose_name_plural = "equipes"
        ordering = ["name"]

    def __str__(self):
        return self.name

    def clean(self):
        super().clean()
        self.name = (self.name or "").strip()
        if self.name.casefold() == NO_TEAM.casefold():
            raise ValidationError({"name": f"“{NO_TEAM}” é reservado; deixe o jogador sem equipe."})

    def save(self, *args, **kwargs):
        self.full_clean(validate_unique=False, validate_constraints=False)
        return super().save(*args, **kwargs)


class Player(models.Model):
    class CareerStatus(models.TextChoices):
        UNKNOWN = "unknown", "Desconhecido"
        ACTIVE = "active", "Ativo"
        INACTIVE = "inactive", "Inativo"
        RETIRED = "retired", "Aposentado"

    nick = models.CharField("nick", max_length=150, db_index=True)
    name = models.CharField("nome", max_length=255)
    nationalities = models.JSONField(
        "nacionalidades",
        default=list,
        blank=True,
        validators=[validate_nationalities]
    )
    career_status = models.CharField(
        "status da carreira",
        max_length=16,
        choices=CareerStatus,
        default=CareerStatus.UNKNOWN
    )
    team = models.ForeignKey(
        Team,
        verbose_name="equipe atual",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="players"
    )
    roles = models.JSONField(
        "funções",
        default=list,
        blank=True,
        validators=[validate_roles]
    )
    years_active = models.CharField(
        "período de atividade informado",
        max_length=255,
        blank=True
    )
    is_major_winner = models.BooleanField("campeão de Major como jogador")
    photo = models.OneToOneField(
        "PlayerPhoto", verbose_name="foto", null=True, blank=True,
        on_delete=models.PROTECT, related_name="owner",
    )

    source = models.CharField("fonte", max_length=150)
    source_id = models.TextField("identificador na fonte")
    source_url = models.URLField("URL original", max_length=4096, blank=True)
    source_collected_at = models.DateTimeField(
        "coletado na origem em",
        null=True,
        blank=True
    )
    created_at = models.DateTimeField("criado em", auto_now_add=True)
    updated_at = models.DateTimeField("atualizado em", auto_now=True)

    class Meta:
        verbose_name = "jogador"
        verbose_name_plural = "jogadores"
        constraints = [
            models.UniqueConstraint(
                fields=["source", "source_id"],
                name="player_source_identity_unique"
            ),
        ]

    def __str__(self):
        return self.nick

    @property
    def current_team(self):
        """Nome da equipe atual; jogador sem equipe retorna "No team"."""
        return self.team.name if self.team_id else NO_TEAM

    def clean(self):
        super().clean()
        errors = {}

        for field in ("years_active", "source_url"):
            if getattr(self, field) is None:
                errors[field] = ["Use uma string vazia para informação ausente."]

        # Validar inclusive valores vazios de tipos incorretos que blank=True ignora.
        for field, validator in (
            ("nationalities", validate_nationalities),
            ("roles", validate_roles)
        ):
            try:
                validator(getattr(self, field))
            except ValidationError as exc:
                errors[field] = exc.messages

        if type(self.is_major_winner) is not bool:
            errors["is_major_winner"] = ["Informe um booleano real."]
        if self.career_status == "retired" and self.team_id is not None:
            errors["team"] = ["Aposentado deve ficar sem equipe."]

        if errors:
            raise ValidationError(errors)

        self.nationalities = [code.upper() for code in self.nationalities]

    def full_clean(self, *args, **kwargs):
        if type(self.is_major_winner) is not bool:
            raise ValidationError({"is_major_winner": "Informe um booleano real."})
        return super().full_clean(*args, **kwargs)

    def save(self, *args, **kwargs):
        self.full_clean()
        return super().save(*args, **kwargs)


class PlayerPhoto(models.Model):
    image = models.BinaryField("foto WebP", null=True, blank=True)
    source_url = models.URLField("URL usada no download", max_length=4096)
    sha256 = models.CharField(max_length=64, blank=True)
    width = models.PositiveSmallIntegerField(null=True, blank=True)
    height = models.PositiveSmallIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "foto do jogador"
        verbose_name_plural = "fotos dos jogadores"


class PlayerTeamHistory(models.Model):
    player = models.ForeignKey(
        Player, verbose_name="jogador", on_delete=models.PROTECT,
        related_name="team_history",
    )
    team = models.ForeignKey(
        Team, verbose_name="equipe", on_delete=models.PROTECT,
        related_name="player_history",
    )
    start_year = models.PositiveSmallIntegerField(
        "ano inicial", validators=[MinValueValidator(1), MaxValueValidator(32767)],
    )
    start_month = models.PositiveSmallIntegerField(
        "mês inicial", validators=[MinValueValidator(1), MaxValueValidator(12)],
    )
    end_year = models.PositiveSmallIntegerField(
        "ano final", null=True, blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(32767)],
    )
    end_month = models.PositiveSmallIntegerField(
        "mês final", null=True, blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(12)],
    )
    is_current = models.BooleanField("passagem atual", default=False)
    condition_original = models.CharField(
        "marcação original", max_length=50, null=True, blank=True,
    )
    source = models.CharField("fonte", max_length=150)
    source_entry_id = models.TextField("identificador da passagem na fonte")

    class Meta:
        verbose_name = "histórico de equipe do jogador"
        verbose_name_plural = "históricos de equipes dos jogadores"
        constraints = [
            models.CheckConstraint(
                condition=models.Q(start_year__range=(1, 32767)),
                name="history_start_year_valid",
            ),
            models.CheckConstraint(
                condition=models.Q(start_month__range=(1, 12)),
                name="history_start_month_valid",
            ),
            models.CheckConstraint(
                condition=models.Q(end_year__isnull=True) | models.Q(end_year__range=(1, 32767)),
                name="history_end_year_valid",
            ),
            models.CheckConstraint(
                condition=models.Q(end_month__isnull=True) | models.Q(end_month__range=(1, 12)),
                name="history_end_month_valid",
            ),
            models.CheckConstraint(
                condition=(models.Q(end_year__isnull=True, end_month__isnull=True)
                           | models.Q(end_year__isnull=False, end_month__isnull=False)),
                name="history_end_complete",
            ),
            models.CheckConstraint(
                condition=(models.Q(is_current=True, end_year__isnull=True, end_month__isnull=True)
                           | models.Q(is_current=False, end_year__isnull=False, end_month__isnull=False)),
                name="history_current_matches_end",
            ),
            models.CheckConstraint(
                condition=(models.Q(end_year__isnull=True)
                           | models.Q(end_year__gt=models.F("start_year"))
                           | models.Q(end_year=models.F("start_year"), end_month__gte=models.F("start_month"))),
                name="history_period_valid",
            ),
            models.CheckConstraint(
                condition=(~models.Q(source__regex=r"^\s*$")
                           & ~models.Q(source_entry_id__regex=r"^\s*$")),
                name="history_source_required",
            ),
            models.CheckConstraint(
                condition=(models.Q(condition_original__isnull=True)
                           | ~models.Q(condition_original__regex=r"^\s*$")),
                name="history_condition_not_blank",
            ),
            models.UniqueConstraint(
                fields=["source", "source_entry_id"], name="history_source_entry_unique",
            ),
        ]

    def clean(self):
        super().clean()
        if isinstance(self.condition_original, str) and not self.condition_original.strip():
            self.condition_original = None
        errors = {}
        for field in ("source", "source_entry_id"):
            value = getattr(self, field)
            if isinstance(value, str) and value and not value.strip():
                errors[field] = "Informe um identificador não vazio."
        has_year, has_month = self.end_year is not None, self.end_month is not None
        if has_year != has_month:
            errors["end_year" if not has_year else "end_month"] = "Preencha ano e mês finais juntos."
        if self.is_current and (has_year or has_month):
            errors["is_current"] = "Uma passagem atual deve ficar sem fim."
        elif not self.is_current and not (has_year and has_month):
            errors["is_current"] = "Uma passagem encerrada exige ano e mês finais."
        period = (self.start_year, self.start_month, self.end_year, self.end_month)
        if all(isinstance(value, int) for value in period):
            if (self.end_year, self.end_month) < (self.start_year, self.start_month):
                errors["end_year"] = "O período final não pode ser anterior ao inicial."
        if errors:
            raise ValidationError(errors)

    @property
    def period_display(self):
        start = f"{self.start_month:02d}/{self.start_year}"
        end = "Present" if self.is_current else f"{self.end_month:02d}/{self.end_year}"
        return f"{start} – {end}"

    def save(self, *args, **kwargs):
        # clean() e os validadores verificam os valores; o banco garante as constraints,
        # inclusive unicidade e escritas em lote, sem consultá-las novamente no save.
        self.full_clean(validate_constraints=False)
        return super().save(*args, **kwargs)


# Um desafio por data: referência ao jogador e cópia fixa da resposta daquele dia.
class DailyChallenge(models.Model):
    date = models.DateField(unique=True)
    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    secret_player = models.ForeignKey(Player, on_delete=models.PROTECT)
    secret_snapshot = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)


# O Histórico tem sorteios e janela de repetição próprios, independentes do Clássico.
class HistoryChallenge(models.Model):
    date = models.DateField(unique=True)
    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    secret_player = models.ForeignKey(Player, on_delete=models.PROTECT)
    secret_snapshot = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)


# Um desafio de logo por data: a equipe secreta é só uma referência (não há snapshot).
class TeamChallenge(models.Model):
    date = models.DateField(unique=True)
    public_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    secret_team = models.ForeignKey(Team, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
