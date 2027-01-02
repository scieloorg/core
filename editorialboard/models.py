import hashlib
import logging
import os

from django.db import IntegrityError, models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _
from modelcluster.fields import ParentalKey
from modelcluster.models import ClusterableModel
from wagtail.admin.panels import FieldPanel, InlinePanel, MultiFieldPanel
from wagtail.models import Orderable
from wagtailautocomplete.edit_handlers import AutocompletePanel

from core.forms import CoreAdminModelForm
from core.models import CommonControlField
from core.utils.standardizer import remove_extra_spaces
from journal.models import Journal
from location.models import Country
from researcher.models import NewResearcher

from . import choices
from .forms import EditorialboardForm


class EditorialBoardMember(CommonControlField, ClusterableModel, Orderable):
    journal = ParentalKey(
        Journal, related_name="editorial_board_member_journal", null=True
    )
    researcher = models.ForeignKey(
        NewResearcher,
        null=True,
        blank=True,
        related_name="+",
        on_delete=models.SET_NULL,
    )
    image = models.ForeignKey(
        "wagtailimages.Image",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        help_text=_("Upload a profile photo of the editorial board member."),
    )
    area = models.TextField(null=True, blank=True)

    # Manual input fields for creating/updating researcher data
    manual_given_names = models.CharField(
        _("Given names"),
        max_length=128,
        blank=True,
        null=True,
        help_text=_("Enter given names if researcher is not in the database"),
    )
    manual_last_name = models.CharField(
        _("Last name"),
        max_length=64,
        blank=True,
        null=True,
        help_text=_("Enter last name if researcher is not in the database"),
    )
    manual_suffix = models.CharField(
        _("Suffix"),
        max_length=16,
        blank=True,
        null=True,
        help_text=_("Enter suffix (e.g., Jr., Sr., III) if applicable"),
    )
    manual_institution_name = models.CharField(
        _("Institution name"),
        max_length=255,
        blank=True,
        null=True,
        help_text=_("Enter institution name if not in the database"),
    )
    manual_institution_acronym = models.CharField(
        _("Institution acronym"),
        max_length=64,
        blank=True,
        null=True,
        help_text=_("Enter institution acronym if applicable"),
    )
    manual_institution_city = models.CharField(
        _("Institution city"),
        max_length=128,
        blank=True,
        null=True,
        help_text=_("Enter institution city"),
    )
    manual_institution_state = models.CharField(
        _("Institution state"),
        max_length=128,
        blank=True,
        null=True,
        help_text=_("Enter institution state/province"),
    )
    manual_institution_country = models.ForeignKey(
        Country,
        verbose_name=_("Institution country"),
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        help_text=_("Select institution country from the list"),
    )
    manual_orcid = models.CharField(
        _("ORCID"),
        max_length=64,
        blank=True,
        null=True,
        help_text=_("Enter ORCID identifier (e.g., 0000-0000-0000-0000)"),
    )
    manual_lattes = models.CharField(
        _("Lattes CV"),
        max_length=64,
        blank=True,
        null=True,
        help_text=_("Enter Lattes CV identifier"),
    )
    manual_email = models.EmailField(
        _("Email"),
        blank=True,
        null=True,
        help_text=_("Enter email address"),
    )

    class Meta:
        unique_together = [("journal", "researcher")]
        indexes = [
            models.Index(
                fields=[
                    "researcher",
                ]
            ),
        ]

    panels = [
        AutocompletePanel("researcher"),
        MultiFieldPanel(
            [
                FieldPanel("manual_given_names"),
                FieldPanel("manual_last_name"),
                FieldPanel("manual_suffix"),
            ],
            heading=_("Manual Entry - Name (if researcher not in database)"),
        ),
        MultiFieldPanel(
            [
                FieldPanel("manual_institution_name"),
                FieldPanel("manual_institution_acronym"),
                FieldPanel("manual_institution_city"),
                FieldPanel("manual_institution_state"),
                AutocompletePanel("manual_institution_country"),
            ],
            heading=_("Manual Entry - Institution (if not in database)"),
        ),
        MultiFieldPanel(
            [
                FieldPanel("manual_orcid"),
                FieldPanel("manual_lattes"),
                FieldPanel("manual_email"),
            ],
            heading=_("Manual Entry - Identifiers"),
        ),
        FieldPanel("image"),
        InlinePanel("role_editorial_board", label=_("Role")),
    ]

    base_form_class = EditorialboardForm

    def __str__(self):
        if self.researcher:
            return f"{self.researcher.fullname} {', '.join(self.role_names)}"
        elif self.manual_given_names or self.manual_last_name:
            name = (
                f"{self.manual_given_names or ''} {self.manual_last_name or ''}".strip()
            )
            return (
                f"{name} {', '.join(self.role_names)}"
                if name
                else "Editorial Board Member"
            )
        return "Editorial Board Member"

    @property
    def role_names(self):
        return [
            role.role_name
            for role in self.role_editorial_board.all()
            if role.role_id is not None
        ]

    @staticmethod
    def autocomplete_custom_queryset_filter(search_term, request=None):
        return EditorialBoardMember.objects.filter(
            researcher__fullname__icontains=search_term
        ).prefetch_related("researcher")

    def autocomplete_label(self):
        return str(self)

    @classmethod
    def _get(
        cls,
        journal,
        researcher,
    ):
        params = dict(
            journal=journal,
            researcher=researcher,
        )
        if researcher and journal:
            return cls.objects.get(**params)
        raise ValueError(
            "EditorialBoardMember._get requires journal and researcher and role"
        )

    @classmethod
    def _create(
        cls,
        user,
        journal,
        researcher,
    ):
        if researcher and journal:
            try:
                obj = cls()
                obj.creator = user
                obj.journal = journal
                obj.researcher = researcher
                obj.save()
                return obj
            except IntegrityError:
                return cls._get(journal, researcher)
        raise ValueError(
            "EditorialBoardMember._create requires journal and researcher and role"
        )

    @classmethod
    def _create_or_update(
        cls,
        user,
        journal,
        researcher,
    ):
        if researcher and journal:
            try:
                return cls._get(journal, researcher)
            except cls.DoesNotExist:
                return cls._create(user, journal, researcher)
        raise ValueError(
            "EditorialBoardMember._create requires journal and researcher and journal"
        )

    @classmethod
    def create_or_update(
        cls,
        user,
        researcher=None,
        journal=None,
        declared_role=None,
        std_role=None,
        editorial_board_initial_year=None,
        editorial_board_final_year=None,
    ):

        role = None
        if std_role or declared_role:
            role = RoleModel.create_or_update(
                user, std_role=std_role, declared_role=declared_role
            )
        editorial_board_member = EditorialBoardMember._create_or_update(
            user,
            journal,
            researcher,
        )

        role_editorial_board = RoleEditorialBoard.create_or_update(
            editorial_board_member,
            role,
            editorial_board_initial_year,
            editorial_board_final_year,
        )
        return editorial_board_member

    @staticmethod
    def _get_journal(journal_title):
        try:
            journal_title = journal_title and journal_title.strip()
            return Journal.objects.get(
                Q(title__icontains=journal_title)
                | Q(official__title__icontains=journal_title)
            )
        except Journal.DoesNotExist as e:
            logging.info(f"EditorialBoard {journal_title} {e}")

    @classmethod
    def get_editorial_board_with_role(cls, journal):
        editorial_board_by_latest_role = {}
        editorial_board_members = cls.objects.filter(journal=journal).prefetch_related(
            "role_editorial_board",
            "researcher__orcid",
            "researcher__affiliation__location",
        )
        for member in editorial_board_members:
            member_role = (
                member.role_editorial_board.filter(role__std_role__isnull=False)
                .order_by("-initial_year")
                .first()
            )
            researcher = member.researcher
            editorial_board_by_latest_role[member_role.role_name].append(
                researcher.data
            )
        return editorial_board_by_latest_role


class RoleEditorialBoard(CommonControlField, Orderable):
    editorial_board = ParentalKey(
        EditorialBoardMember, related_name="role_editorial_board"
    )
    role = models.ForeignKey(
        "RoleModel", null=True, blank=True, related_name="+", on_delete=models.SET_NULL
    )
    initial_year = models.DateField(blank=True, null=True)
    final_year = models.DateField(blank=True, null=True)

    panels = [
        AutocompletePanel("role"),
        FieldPanel("initial_year"),
        FieldPanel("final_year"),
    ]

    def __str__(self):
        return f"{self.role}"

    @property
    def role_name(self):
        try:
            return self.role.std_role or self.role.declared_role
        except AttributeError:
            return None

    @classmethod
    def get(
        cls,
        editorial_board_member,
        role,
        initial_year,
        final_year,
    ):
        params = dict(
            editorial_board=editorial_board_member,
            role=role,
            initial_year=initial_year,
            final_year=final_year,
        )
        if editorial_board_member and role:
            return cls.objects.get(**params)
        raise ValueError(
            "RoleEditorialBoard.get requires editorial_board_member and role"
        )

    @classmethod
    def create(
        cls,
        editorial_board_member,
        role,
        initial_year,
        final_year,
    ):
        obj = cls()
        obj.editorial_board = editorial_board_member
        obj.role = role
        obj.initial_year = initial_year
        obj.final_year = final_year
        obj.save()
        return obj

    @classmethod
    def create_or_update(
        cls,
        editorial_board_member,
        role,
        initial_year,
        final_year,
    ):
        try:
            return cls.get(editorial_board_member, role, initial_year, final_year)
        except cls.DoesNotExist:
            return cls.create(editorial_board_member, role, initial_year, final_year)


class EditorialBoardHTML(models.Model):
    scielo_journal = models.ForeignKey(
        "journal.SciELOJournal",
        on_delete=models.CASCADE,
        related_name="editorial_board_html",
        verbose_name=_("SciELO Journal"),
    )
    language = models.CharField(
        _("Language"),
        max_length=5,
        choices=choices.EDBOARD_LANGUAGES_HTML_CLASSIC_WEBSITE,
        null=True,
        blank=True,
    )
    source_url = models.URLField(_("Source URL"), max_length=500, null=True, blank=True)
    raw_html = models.TextField(_("Raw HTML"), null=True, blank=True)
    edboard_html = models.TextField(
        _("Editorial board HTML"), null=True, blank=True
    )
    content_hash = models.CharField(
        _("Content hash"), max_length=64, null=True, blank=True
    )
    status = models.CharField(
        _("Status"),
        max_length=20,
        choices=choices.EDBOARD_FETCH_STATUS,
        null=True,
        blank=True,
    )
    http_status = models.PositiveSmallIntegerField(
        _("HTTP status"), null=True, blank=True
    )
    detail = models.JSONField(_("Detail"), null=True, blank=True)
    fetched_at = models.DateTimeField(_("Fetched at"), auto_now=True, null=True)

    panels = [
        FieldPanel("scielo_journal", read_only=True),
        FieldPanel("language", read_only=True),
        FieldPanel("source_url", read_only=True),
        FieldPanel("status", read_only=True),
        FieldPanel("http_status", read_only=True),
        FieldPanel("fetched_at", read_only=True),
        FieldPanel("detail", read_only=True),
        FieldPanel("edboard_html", read_only=True),
        FieldPanel("raw_html", read_only=True),
    ]

    class Meta:
        verbose_name = _("Editorial board HTML")
        verbose_name_plural = _("Editorial board HTML")
        constraints = [
            models.UniqueConstraint(
                fields=["scielo_journal", "language"],
                name="unique_edboard_html_journal_language",
            ),
        ]
        indexes = [
            models.Index(fields=["status"]),
            models.Index(fields=["language"]),
        ]

    def __str__(self):
        return f"{self.scielo_journal} ({self.language or '-'}) {self.status or ''}".strip()

    @classmethod
    def record(cls, scielo_journal, language, source_url, http_status=None, raw_html=None, edboard_html=None):
        """
        Grava uma coleta. O HTML anterior permanece quando esta tentativa falha.
        """
        defaults = {
            "source_url": source_url,
            "http_status": http_status,
            "detail": None,
        }
        if raw_html:
            defaults.update(
                status=choices.EDBOARD_FETCH_STATUS_OK,
                raw_html=raw_html,
                edboard_html=edboard_html,
                content_hash=hashlib.sha256(raw_html.encode("utf-8")).hexdigest(),
            )
        else:
            defaults["status"] = (
                choices.EDBOARD_FETCH_STATUS_NOT_FOUND
                if http_status in {404, 410}
                else choices.EDBOARD_FETCH_STATUS_ERROR
            )
        obj, _created = cls.objects.update_or_create(
            scielo_journal=scielo_journal,
            language=language,
            defaults=defaults,
        )
        return obj

    @classmethod
    def get_extracted_html(cls, scielo_journal, language_code):
        """
        HTML extraído da página clássica. O idioma da página vem primeiro;
        se ele não tiver conteúdo, segue a ordem de
        EDBOARD_LANGUAGES_HTML_CLASSIC_WEBSITE.
        """
        language = (language_code or "")[:2]
        by_language = {
            board.language: board.edboard_html
            for board in cls.objects.filter(
                scielo_journal=scielo_journal,
                status=choices.EDBOARD_FETCH_STATUS_OK,
                edboard_html__isnull=False,
            ).exclude(edboard_html="")
        }
        languages = [
            code for code, _label in choices.EDBOARD_LANGUAGES_HTML_CLASSIC_WEBSITE
        ]
        if language in languages:
            start = languages.index(language)
            languages = languages[start:] + languages[:start]
        return next((by_language[code] for code in languages if code in by_language), None)


class EditorialBoardMemberFile(models.Model):
    attachment = models.ForeignKey(
        "wagtaildocs.Document",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    is_valid = models.BooleanField(_("Is valid?"), default=False, blank=True, null=True)
    line_count = models.IntegerField(
        _("Number of lines"), default=0, blank=True, null=True
    )

    def filename(self):
        return os.path.basename(self.attachment.name)

    panels = [FieldPanel("attachment")]


class RoleModel(CommonControlField):
    std_role = models.CharField(
        _("Role"), max_length=16, choices=choices.ROLE, null=True, blank=True
    )
    declared_role = models.CharField(
        _("Declared Role"), max_length=128, null=True, blank=True
    )

    base_form_class = CoreAdminModelForm

    class Meta:
        unique_together = ["declared_role", "std_role"]
        indexes = [
            models.Index(
                fields=[
                    "declared_role",
                ]
            ),
            models.Index(
                fields=[
                    "std_role",
                ]
            ),
        ]

    def __str__(self):
        return f"{self.std_role} | {self.declared_role}"

    @staticmethod
    def autocomplete_custom_queryset_filter(any_value, request=None):
        return RoleModel.objects.filter(
            Q(declared_role__icontains=any_value) | Q(std_role__icontains=any_value)
        )

    def autocomplete_label(self):
        return f"{self.std_role} | {self.declared_role}"

    @classmethod
    def create_or_update(
        cls,
        user,
        declared_role,
        std_role,
    ):
        if declared_role or std_role:
            try:
                declared_role = remove_extra_spaces(declared_role)
                std_role = remove_extra_spaces(std_role)
                std_role = std_role or RoleModel.get_std_role(declared_role)
                return cls._get(declared_role, std_role)
            except cls.DoesNotExist:
                return cls._create(user, declared_role, std_role)
        raise ValueError(
            "RoleModel.create_or_update requires declared_role or std_role"
        )

    @classmethod
    def _get(
        cls,
        declared_role,
        std_role,
    ):
        if declared_role or std_role:
            try:
                return cls.objects.get(declared_role=declared_role, std_role=std_role)
            except cls.MultipleObjectsReturned:
                return cls.objects.filter(
                    declared_role=declared_role, std_role=std_role
                ).first()
        raise ValueError("RoleModel.get requires declared_role or std_role")

    @classmethod
    def _create(
        cls,
        user,
        declared_role,
        std_role,
    ):
        if declared_role or std_role:
            try:
                obj = cls()
                obj.creator = user
                obj.declared_role = declared_role
                obj.std_role = std_role
                obj.save()
                return obj
            except IntegrityError:
                return cls.objects.get(declared_role=declared_role, std_role=std_role)

        raise ValueError("RoleModel.create requires declared_role or std_role")

    @staticmethod
    def get_std_role(declared_role):
        # EDITOR_IN_CHIEF = "in-chief"
        # EXECUTIVE_EDITOR = "executive"
        # ASSOCIATE_EDITOR = "associate"
        # TECHNICAL_TEAM = "technical"
        if not declared_role:
            return None
        declared_role = declared_role.lower()
        if "chef" in declared_role:
            return choices.EDITOR_IN_CHIEF
        if len(declared_role.split()) == 1 or "exec" in declared_role:
            return choices.EXECUTIVE_EDITOR
        if (
            "assoc" in declared_role
            or "área" in declared_role
            or "seç" in declared_role
            or "cient" in declared_role
            or "editor " in declared_role
            or "section" in declared_role
        ):
            return choices.ASSOCIATE_EDITOR

    @classmethod
    def load(cls, user):
        for item in choices.ROLE:
            std_role, declared_role = item
            cls.create_or_update(
                user,
                declared_role=declared_role,
                std_role=std_role,
            )
