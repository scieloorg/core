import csv
import hashlib
import logging
import os
import re
import unicodedata
from datetime import datetime

import nh3
from django.contrib.auth import get_user_model
from django.core.validators import RegexValidator
from django.forms import TextInput
from django.db import IntegrityError, models
from django.db.models import Exists, OuterRef, Prefetch, Q
from django.utils.safestring import mark_safe
from django.utils.translation import gettext_lazy as _
from modelcluster.fields import ParentalKey
from modelcluster.models import ClusterableModel
from wagtail.admin.panels import FieldPanel, InlinePanel, ObjectList, TabbedInterface
from wagtail.fields import RichTextField
from wagtail.models import Orderable
from wagtailautocomplete.edit_handlers import AutocompletePanel
from wagtail.models.sites import Site

from collection.models import Collection
from core.choices import MONTHS, LICENSE_TYPES
from core.exceptions import LegacyKeysExportNotAllowedError, LegacyKeysNotFoundError
from core.forms import CoreAdminModelForm
from core.models import (
    BaseExporter,
    BaseLegacyRecord,
    CommonControlField,
    FileWithLang,
    Language,
    License,
    RichTextWithLanguage,
    SocialNetwork,
    TextWithLang,
    CharFieldLangMixin,
    RawOrganizationMixin,
)
from core.utils import date_utils
from core.utils.thread_context import get_current_collections, get_current_user
from institution.models import (
    BaseHistoryItem,
    CopyrightHolder,
    Owner,
    Publisher,
    Sponsor,
)
from journal import choices
from journal.exceptions import (
    IndexedAtCreationOrUpdateError,
    JournalCreateOrUpdateError,
    JournalGetError,
    MissionCreateOrUpdateError,
    MissionGetError,
    OfficialJournalCreateOrUpdateError,
    OfficialJournalGetError,
    SciELOJournalCreateOrUpdateError,
    SciELOJournalGetError,
    StandardCreationOrUpdateError,
    SubjectCreationOrUpdateError,
    TitleInDatabaseCreationOrUpdateError,
    WosdbCreationOrUpdateError,
)
from journal.forms import (
    JournalAcronInput,
    SciELOJournalModelForm,
)
from location.models import Country, Location
from organization.dynamic_models import (
    OrgLevelCopyrightHolder,
    OrgLevelOwner,
    OrgLevelPublisher,
    OrgLevelSponsor,
)
from organization.models import HELP_TEXT_ORGANIZATION, Organization
from thematic_areas.models import ThematicArea
from vocabulary.models import Vocabulary
from tracker.models import UnexpectedEvent

HELP_TEXT_INSTITUTION = _(
    "Institution data originally provided. This field is for reference only."
)

User = get_user_model()


class OfficialJournal(CommonControlField, ClusterableModel):
    """
    Class that represent the Official Journal
    """

    title = models.TextField(_("ISSN Title"), null=True, blank=True)
    iso_short_title = models.TextField(_("ISO Short Title"), null=True, blank=True)
    new_title = models.ForeignKey(
        "self",
        verbose_name=_("New Title"),
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="new_title_journal",
    )
    old_title = models.ManyToManyField("self", blank=True)
    previous_journal_titles = models.TextField(
        _("Previous Journal titles"), null=True, blank=True
    )
    next_journal_title = models.TextField(
        _("Next Journal Title"), null=True, blank=True
    )
    initial_year = models.CharField(
        _("Initial Year"), max_length=4, blank=True, null=True
    )
    initial_month = models.CharField(
        _("Month Year"), max_length=2, choices=MONTHS, blank=True, null=True
    )
    initial_volume = models.CharField(
        _("Initial Volume"), max_length=32, null=True, blank=True
    )
    initial_number = models.CharField(
        _("Initial Number"), max_length=32, null=True, blank=True
    )
    terminate_year = models.CharField(
        _("Termination year"), max_length=4, null=True, blank=True
    )
    terminate_month = models.CharField(
        _("Termination month"), max_length=2, choices=MONTHS, null=True, blank=True
    )
    final_volume = models.CharField(
        _("Final Volume"), max_length=32, null=True, blank=True
    )
    final_number = models.CharField(
        _("Final Number"), max_length=32, null=True, blank=True
    )
    issn_print = models.CharField(_("Print ISSN"), max_length=9, null=True, blank=True)
    issn_electronic = models.CharField(
        _("Electronic ISSN"), max_length=9, null=True, blank=True
    )
    issn_print_is_active = models.BooleanField(
        verbose_name=_("ISSN Print is active"), default=False
    )
    issnl = models.CharField(_("ISSNL"), max_length=9, null=True, blank=True)

    country = models.ForeignKey(
        Country,
        verbose_name=_("Country"),
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )

    panels_titles = [
        FieldPanel("title"),
        AutocompletePanel("country"),
        FieldPanel("iso_short_title"),
        InlinePanel("parallel_title", label=_("Parallel titles")),
        AutocompletePanel("old_title"),
        AutocompletePanel("new_title"),
        FieldPanel("previous_journal_titles"),
        FieldPanel("next_journal_title"),
    ]

    panels_dates = [
        FieldPanel("initial_year"),
        FieldPanel("initial_month"),
        FieldPanel("terminate_year"),
        FieldPanel("terminate_month"),
        FieldPanel("initial_volume"),
        FieldPanel("initial_number"),
        FieldPanel("final_volume"),
        FieldPanel("final_number"),
    ]

    panels_issns = [
        FieldPanel("issn_print"),
        FieldPanel("issn_print_is_active"),
        FieldPanel("issn_electronic"),
        FieldPanel("issnl"),
    ]

    edit_handler = TabbedInterface(
        [
            ObjectList(panels_titles, heading=_("Titles")),
            ObjectList(panels_dates, heading=_("Dates")),
            ObjectList(panels_issns, heading=_("Issns")),
        ]
    )

    base_form_class = CoreAdminModelForm

    class Meta:
        verbose_name = _("Journal (ISSN)")
        verbose_name_plural = _("Journals (ISSN)")
        indexes = [
            models.Index(
                fields=[
                    "title",
                ]
            ),
            models.Index(
                fields=[
                    "initial_year",
                ]
            ),
            models.Index(
                fields=[
                    "issn_print",
                ]
            ),
            models.Index(
                fields=[
                    "issn_electronic",
                ]
            ),
        ]
        ordering = ["title"]

    autocomplete_search_field = "title"

    def autocomplete_label(self):
        return str(self)

    def __unicode__(self):
        return f"{self.title} {self.issns} {self.country}"

    def __str__(self):
        return f"{self.title} {self.issns} {self.country}"

    @property
    def issns(self):
        return "|".join(i for i in [self.issn_electronic, self.issn_print] if i)

    @property
    def data(self):
        d = {
            "official_journal__title": self.title,
            "official_journal__initial_year": self.initial_year,
            "official_journal__issn_print": self.issn_print,
            "official_journal__issn_electronic": self.issn_electronic,
            "official_journal__issnl": self.issnl,
        }
        return d

    @classmethod
    def get(cls, issn_print=None, issn_electronic=None, issnl=None):
        filters = Q()

        if issn_print:
            filters |= Q(issn_print=issn_print)
        if issn_electronic:
            filters |= Q(issn_electronic=issn_electronic)
        if filters:
            return cls.objects.get(filters)
        if issnl:
            return cls.objects.get(issnl=issnl)
        raise OfficialJournalGetError(
            "OfficialJournal.get requires issn_print or issn_electronic or issnl"
        )

    @classmethod
    def create_or_update(
        cls,
        user,
        issn_print=None,
        issn_electronic=None,
        issnl=None,
        title=None,
        issn_print_is_active=None,
    ):
        try:
            obj = cls.get(
                issn_print=issn_print, issn_electronic=issn_electronic, issnl=issnl
            )
            obj.updated_by = user
        except cls.DoesNotExist:
            obj = cls()
            obj.creator = user
        except (OfficialJournalGetError, cls.MultipleObjectsReturned) as e:
            raise OfficialJournalCreateOrUpdateError(
                _("Unable to create or update official journal {}").format(e)
            )

        obj.issnl = issnl or obj.issnl
        obj.issn_electronic = issn_electronic or obj.issn_electronic
        obj.issn_print = issn_print or obj.issn_print
        obj.title = title or obj.title
        obj.issn_print_is_active = issn_print_is_active or obj.issn_print_is_active
        obj.save()

        return obj

    def add_old_title(self, user, title):
        if not title:
            return
        old_title = OfficialJournal.objects.filter(title=title).first()
        if not old_title:
            old_title = OfficialJournal.objects.create(title=title, creator=user)
        self.old_title.add(old_title)
        # M2M .add() grava diretamente na tabela intermediária; não precisa de self.save()

    def add_new_title(self, user, title):
        if not title:
            return
        new_title = OfficialJournal.objects.filter(title=title).first()
        if not new_title:
            new_title = OfficialJournal.objects.create(title=title, creator=user)
        self.new_title = new_title
        # Não faz save() aqui; chamador é responsável por salvar

    @property
    def parallel_titles(self):
        return JournalParallelTitle.objects.filter(official_journal=self)


class Journal(CommonControlField, ClusterableModel):
    """
    A class used to represent a journal model designed in the SciELO context.

    Attributes
    ----------
    official : official journal class object
        journal model that contains only official data registered in the ISSN.

    Methods
    -------
    TODO
    """

    official = models.ForeignKey(
        OfficialJournal,
        verbose_name=_("ISSN Journal"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    title = models.TextField(_("Journal Title"), null=True, blank=True)
    short_title = models.TextField(_("Short Title"), null=True, blank=True)
    logo = models.ForeignKey(
        "wagtailimages.Image",
        on_delete=models.SET_NULL,
        related_name="+",
        null=True,
        blank=True,
    )
    submission_online_url = models.URLField(
        _("Submission online URL"), null=True, blank=True
    )

    contact_name = models.TextField(null=True, blank=True)
    contact_address = models.TextField(_("Address"), null=True, blank=True)
    contact_location = models.ForeignKey(
        Location, on_delete=models.SET_NULL, null=True, blank=True
    )

    open_access = models.CharField(
        _("Open Access status"),
        max_length=10,
        choices=choices.OA_STATUS,
        null=True,
        blank=True,
    )

    url_oa = models.URLField(
        _("Open Science accordance form"),
        null=True,
        blank=True,
        help_text=mark_safe(
            _(
                """Suggested form: <a target='_blank' href='https://wp.scielo.org/wp-content/uploads/Formulario-de-Conformidade-Ciencia-Aberta.docx'>https://wp.scielo.org/wp-content/uploads/Formulario-de-Conformidade-Ciencia-Aberta.docx</a>"""
            )
        ),
    )
    main_collection = models.ForeignKey(
        Collection,
        verbose_name=_("Main Collection"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    frequency = models.CharField(
        _("Frequency"),
        max_length=4,
        choices=choices.FREQUENCY,
        null=True,
        blank=True,
    )
    publishing_model = models.CharField(
        _("Publishing Model"),
        max_length=16,
        choices=choices.PUBLISHING_MODEL,
        null=True,
        blank=True,
    )
    subject_descriptor = models.ManyToManyField(
        "SubjectDescriptor",
        verbose_name=_("Subject Descriptors"),
        blank=True,
    )
    subject = models.ManyToManyField(
        "Subject",
        verbose_name=_("Study Areas"),
        blank=True,
    )
    wos_db = models.ManyToManyField(
        "WebOfKnowledge",
        verbose_name=_("Web of Knowledge Databases"),
        blank=True,
    )
    wos_area = models.ManyToManyField(
        "WebOfKnowledgeSubjectCategory",
        verbose_name=_("Web of Knowledge Subject Categories"),
        blank=True,
    )
    text_language = models.ManyToManyField(
        Language,
        verbose_name=_("Text Languages"),
        related_name="text_language",
        blank=True,
    )
    abstract_language = models.ManyToManyField(
        Language,
        verbose_name=_("Abstract Languages"),
        related_name="abstract_language",
        blank=True,
    )
    standard = models.ForeignKey(
        "Standard",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    alphabet = models.CharField(
        _("Alphabet"),
        max_length=4,
        choices=choices.ALPHABET_OF_TITLE,
        null=True,
        blank=True,
    )
    type_of_literature = models.CharField(
        _("Type of Literature"),
        max_length=4,
        choices=choices.LITERATURE_TYPE,
        null=True,
        blank=True,
    )
    treatment_level = models.CharField(
        _("Treatment Level"),
        max_length=4,
        choices=choices.TREATMENT_LEVEL,
        null=True,
        blank=True,
    )
    level_of_publication = models.CharField(
        _("Level of Publication"),
        max_length=2,
        choices=choices.PUBLICATION_LEVEL,
        null=True,
        blank=True,
    )
    national_code = models.TextField(
        _("National Code"),
        null=True,
        blank=True,
    )
    classification = models.TextField(
        _("Classification"),
        null=True,
        blank=True,
    )
    vocabulary = models.ForeignKey(
        Vocabulary,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        help_text=_(
            "As palavras-chave devem ser extraídas de thesaurus,dicionários temáticos ou listas controladas nos idiomas que o periódico pública."
        ),
    )
    indexed_at = models.ManyToManyField(
        "IndexedAt",
        verbose_name=_("Indexed At"),
        blank=True,
        help_text=_(
            "Standardized values from recognized scientific databases, such as: Dimensions, DOAJ, Google Scholar, Latindex, MEDLINE, SCImago, etc."
        ),
    )
    additional_indexed_at = models.ManyToManyField(
        "AdditionalIndexedAt",
        verbose_name=_("Additional Index At"),
        blank=True,
        help_text=_(
            "Values from additional scientific databases that are not standardized."
        ),
    )
    journal_url = models.URLField(
        _("Journal URL"),
        null=True,
        blank=True,
    )
    use_license = models.ForeignKey(
        License,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
    )
    journal_use_license = models.ForeignKey(
        "JournalLicense",
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
    )
    center_code = models.TextField(
        _("Center code"),
        blank=True,
        null=True,
    )
    identification_number = models.CharField(
        _("Identification Number"),
        max_length=9,
        blank=True,
        null=True,
    )
    ftp = models.CharField(
        _("Ftp"),
        max_length=3,
        blank=True,
        null=True,
    )
    user_subscription = models.CharField(
        _("User Subscription"),
        max_length=3,
        blank=True,
        null=True,
    )
    subtitle = models.TextField(
        _("Subtitle"),
        blank=True,
        null=True,
    )
    section = models.CharField(
        _("Section"),
        max_length=255,
        blank=True,
        null=True,
    )
    has_supplement = models.TextField(
        _("Has Supplement"),
        blank=True,
        null=True,
    )
    is_supplement = models.CharField(
        _("Is supplement"),
        max_length=255,
        blank=True,
        null=True,
    )
    acronym_letters = models.CharField(
        _("Acronym Letters"),
        max_length=8,
        blank=True,
        null=True,
    )
    author_name = models.TextField(
        blank=True,
        null=True,
        verbose_name=_("Authors names"),
        help_text=_(
            "For compound surnames, create clear identification [uppercase, bold, and/or hyphen]"
        ),
    )
    manuscript_length = models.IntegerField(
        blank=True,
        null=True,
        verbose_name=_("Manuscript Length"),
        help_text=_("Manuscript Length (consider spacing)"),
    )
    format_check_list = models.ManyToManyField(
        "ArticleSubmissionFormatCheckList",
        blank=True,
    )
    digital_pa = models.ManyToManyField(
        "DigitalPreservationAgency",
        blank=True,
        verbose_name=_("DigitalPreservationAgency"),
    )
    crossref_configuration = models.ForeignKey(
        "doi_manager.CrossRefConfiguration",
        verbose_name=_("CrossRef Configuration"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    valid = models.BooleanField(default=False, null=True, blank=True)

    autocomplete_search_field = "title"

    def autocomplete_label(self):
        return str(self)

    @staticmethod
    def autocomplete_custom_queryset_filter(search_term):
        user = get_current_user()

        if not user or not user.is_authenticated:
            return Journal.objects.none()

        queryset = Journal.objects
        if user.is_superuser:
            return queryset.filter(title__icontains=search_term)

        collections = get_current_collections()
        if not collections:
            return queryset.none()

        return (
            queryset.filter(title__icontains=search_term)
            .filter(
                Q(scielojournal__collection__in=collections)
                | Q(main_collection__in=collections)
            )
            .distinct()
        )

    base_form_class = CoreAdminModelForm
    panels_titles = [
        AutocompletePanel("official"),
        FieldPanel("title"),
        FieldPanel("short_title"),
        InlinePanel("other_titles", label=_("Other titles")),
    ]

    panels_scope_and_about = [
        InlinePanel("mission", label=_("Mission")),
        InlinePanel("history", label=_("Brief History")),
        InlinePanel("focus", label=_("Focus and Scope")),
        AutocompletePanel("subject"),
        InlinePanel("thematic_area", label=_("Thematic Areas")),
        AutocompletePanel("subject_descriptor"),
        AutocompletePanel("wos_area"),
        AutocompletePanel("wos_db"),
        AutocompletePanel("indexed_at"),
        AutocompletePanel("additional_indexed_at"),
        AutocompletePanel("vocabulary"),
        InlinePanel(
            "title_in_database", label=_("Title in Database")
        ),
    ]

    panels_institutions = [
        InlinePanel("owner_history", label=_("Owner")),
        InlinePanel("publisher_history", label=_("Publisher")),
        InlinePanel("sponsor_history", label=_("Sponsor")),
        InlinePanel(
            "copyright_holder_history",
            label=_("Copyright Holder"),
            classname="collapsed",
        ),
    ]

    panels_website = [
        FieldPanel("contact_name"),
        FieldPanel("contact_address"),
        AutocompletePanel("contact_location"),
        InlinePanel("journal_email", label=_("Contact e-mail")),
        FieldPanel("logo", heading=_("Logo")),
        # FieldPanel("journal_url"),
        InlinePanel(
            "related_journal_urls", label=_("Journal Urls")
        ),
        FieldPanel("submission_online_url"),
        FieldPanel("main_collection"),
        InlinePanel("social_networks", label=_("Social Network")),
        FieldPanel("frequency"),
        FieldPanel("publishing_model"),
        FieldPanel("standard"),
    ]

    panels_open_science = [
        FieldPanel("open_access"),
        FieldPanel("url_oa"),
        InlinePanel(
            "open_science_form_files", label=_("Open Science accordance form")
        ),
        FieldPanel("journal_use_license"),
        InlinePanel("open_access_text", label=_("Open Access")),
        InlinePanel("open_data", label=_("Open data")),
        InlinePanel("preprint", label=_("Preprint")),
        InlinePanel("peer_review", label=_("Peer review")),
        InlinePanel(
            "open_science_compliance",
            label=_("Open Science Compliance"),
            classname="collapsed",
        ),
    ]

    panels_notes = [InlinePanel("notes", label=_("Notes"))]

    panels_legacy_compatibility_fields = [
        FieldPanel("alphabet"),
        FieldPanel("classification"),
        FieldPanel("national_code"),
        FieldPanel("type_of_literature"),
        FieldPanel("treatment_level"),
        FieldPanel("level_of_publication"),
        FieldPanel("center_code"),
        FieldPanel("identification_number"),
        FieldPanel("ftp"),
        FieldPanel("user_subscription"),
        FieldPanel("subtitle"),
        FieldPanel("section"),
        FieldPanel("has_supplement"),
        FieldPanel("is_supplement"),
        FieldPanel("acronym_letters"),
    ]

    # Campos que não ficam visíveis para a equipe editorial / editores
    panels_policy_and_instructions = [
        AutocompletePanel("digital_pa"),
        InlinePanel("editorial_policy", label=_("Editorial Policy")),
        InlinePanel("preparing_manuscript", label=_("Preparing Manuscript")),
        InlinePanel(
            "supp_docs_submission",
            label=_("Supplementary Documents Required for Submission"),
        ),
        InlinePanel("acknowledgements", label=_("Acknowledgements")),
        FieldPanel("author_name"),
        FieldPanel("manuscript_length"),
        AutocompletePanel("text_language"),
        AutocompletePanel("abstract_language"),
    ]

    edit_handler = TabbedInterface(
        [
            ObjectList(panels_titles, heading=_("Title")),
            ObjectList(panels_institutions, heading=_("Institutions")),
            ObjectList(panels_website, heading=_("Website")),
            ObjectList(panels_scope_and_about, heading=_("Focus and Scope")),
            ObjectList(panels_open_science, heading=_("Open Science")),
            ObjectList(
                panels_policy_and_instructions,
                heading=_("Policies and Instructions for Authors"),
            ),
        ]
    )

    class Meta:
        verbose_name = _("Journal")
        verbose_name_plural = _("Journals")
        ordering = ("title",)
        indexes = [
            models.Index(
                fields=[
                    "official",
                ]
            ),
            models.Index(
                fields=[
                    "title",
                ]
            ),
            models.Index(
                fields=[
                    "use_license",
                ]
            ),
            models.Index(
                fields=[
                    "publishing_model",
                ]
            ),
        ]

    @property
    def crossmark_doi_is_active(self):
        return self.crossmark_policy.filter(is_active=True).exists()

    @property
    def owner_names(self):
        items = []
        for item in self.owner_history.all():
            items.append(item.institution_name)
        return items

    @property
    def owner_data(self):
        owners = list(
            self.owner_history.select_related(
                "institution__institution", "institution__institution__location"
            ).all()
        )
        for p in owners:
            return p.data
        return {}

    @property
    def publisher_names(self):
        items = []
        for item in self.publisher_history.all():
            items.append(item.institution_name)
        return items

    @property
    def sponsors(self):
        items = []
        for item in self.sponsor_history.all():
            items.append(item.institution_name)
        return items

    @property
    def copyright_holders(self):
        items = []
        for item in self.copyright_holder_history.all():
            items.append(item.institution_name)
        return items

    def is_indexed_at(self, db_acronym):
        if not db_acronym:
            raise ValueError("Journal.is_indexed_at requires db_acronym")
        # Usar exists() é mais eficiente
        return self.indexed_at.filter(acronym=db_acronym).exists()

    @property
    def journal_acrons(self):
        return (
            self.scielojournal_set.select_related("collection")
            .filter(collection__is_active=True)
            .values_list("collection__acron3", flat=True)
        )
    
    def get_url_logo(self, root_url=None):
        if not self.logo:
            return None

        if not self.logo.file or not os.path.exists(self.logo.file.path):
            return None

        url = self.logo.file.url
        if root_url:
            return f"{root_url}{url}"
        try:
            site = Site.objects.get(is_default_site=True)
            return f"{site.root_url}{url}"
        except Site.DoesNotExist:
            return url

    @classmethod
    def get_journal_queryset_with_active_collections(cls):
        """
        Returns a queryset of Journal objects with related SciELOJournal objects
        that have active collections.
        """
        return cls.objects.select_related("official").prefetch_related(
            Prefetch(
                "scielojournal_set",
                queryset=SciELOJournal.objects.select_related("collection").filter(
                    collection__is_active=True
                ),
                to_attr="active_collections",
            )
        )

    @property
    def issns(self):
        official = self.official
        issns = []
        if official:
            if official.issn_electronic:
                issns.append(official.issn_electronic)
            if official.issn_print:
                issns.append(official.issn_print)
        return issns

    @property
    def data(self):
        d = {}

        if self.official:
            d.update(self.official.data)

        d.update(
            {
                "journal__title": self.title,
                "journal__short_title": self.short_title,
                "journal__submission_online_url": self.submission_online_url,
            }
        )

        return d

    @classmethod
    def get(
        cls,
        official_journal=None,
        issn_print=None,
        issn_electronic=None,
    ):

        queryset = cls.objects.select_related("official")
        if official_journal:
            return queryset.get(official=official_journal)

        issns = []
        if issn_electronic:
            issns.append(issn_electronic)
        if issn_print:
            issns.append(issn_print)
        if issns:
            return queryset.filter(
                Q(official__issn_print__in=issns)
                | Q(official__issn_electronic__in=issns)
            ).first()

        raise JournalGetError(
            "Journal.get requires offical_journal or issn_print or issn_electronic parameter"
        )

    @classmethod
    def create_or_update(
        cls,
        user,
        official_journal,
        title=None,
        short_title=None,
        submission_online_url=None,
        open_access=None,
    ):
        try:
            obj = cls.get(official_journal)
            obj.updated_by = user
        except cls.DoesNotExist:
            obj = cls()
            obj.creator = user
        except (JournalGetError, cls.MultipleObjectsReturned) as e:
            raise JournalCreateOrUpdateError(
                _("Unable to create or update journal {}").format(e)
            )

        obj.official = official_journal or obj.official
        obj.title = title or obj.title
        obj.short_title = short_title or obj.short_title
        obj.submission_online_url = submission_online_url or obj.submission_online_url
        obj.open_access = open_access or obj.open_access
        obj.save()

        return obj

    def __unicode__(self):
        return f"{self.title}" or f"{self.official}"

    def __str__(self):
        return f"{self.title}" or f"{self.official}"

    def articlemeta_format(self, collection):
        # Evita importacao circular
        from .formats.articlemeta_format import get_articlemeta_format_title

        return get_articlemeta_format_title(self, collection)

    @classmethod
    def select_items(
        cls,
        collection_acron_list=None,
        journal_acron_list=None,
        from_date=None,
        until_date=None,
        days_to_go_back=None,
    ):
        params = {}
        if from_date or until_date or days_to_go_back:
            from_date_str, until_date_str = date_utils.get_date_range(
                from_date, until_date, days_to_go_back
            )
            params["updated__range"] = (from_date_str, until_date_str)
        if collection_acron_list:
            params["scielojournal__collection__acron3__in"] = collection_acron_list
        if journal_acron_list:
            params["scielojournal__journal_acron__in"] = journal_acron_list
        return cls.objects.filter(**params).distinct()

    @classmethod
    def get_journal_issns(
        cls,
        collection_acron_list=None,
        journal_acron_list=None,
        from_date=None,
        until_date=None,
        days_to_go_back=None,
    ):
        """
        Versão alternativa que segue o padrão do select_items() com suporte a datas.

        Similar ao método get_issn_list() existente, mas:
        - Retorna tuplas (issn_print, issn_electronic) ao invés de dicionário
        - Mantém a associação entre ISSNs do mesmo periódico
        - Suporta filtros de data como select_items()

        Args:
            collection_acron_list (list): Lista de acrônimos de coleções
            journal_acron_list (list): Lista de acrônimos de periódicos
            from_date (str): Data inicial para filtro de atualização
            until_date (str): Data final para filtro de atualização
            days_to_go_back (int): Dias para voltar a partir de hoje

        Returns:
            QuerySet: Tuplas de (issn_print, issn_electronic)
        """
        qs = cls.select_items(
            collection_acron_list,
            journal_acron_list,
            from_date,
            until_date,
            days_to_go_back,
        )
        return (
            qs.select_related("official")
            .values_list("official__issn_print", "official__issn_electronic")
            .distinct()
        )

    @classmethod
    def get_issn_list(cls, collection_acron_list=None, journal_acron_list=None):
        qs = cls.select_items(collection_acron_list, journal_acron_list)
        return {
            "issn_print_list": qs.select_related("official")
            .values_list("official__issn_print", flat=True)
            .distinct(),
            "issn_electronic_list": qs.select_related("official")
            .values_list("official__issn_electronic", flat=True)
            .distinct(),
        }

    @property
    def collection_acrons(self):
        return "|".join(
            self.scielojournal_set.select_related("collection")
            .values_list("collection__acron3", flat=True)
        )

    @classmethod
    def get_ids(cls, collection_acron_list=None, journal_acron_list=None):
        return cls.select_items(
            collection_acron_list, journal_acron_list
        ).values_list("id", flat=True).distinct()

    def select_collections(self, collection_acron_list=None, is_active=None):
        params = {}
        if is_active:
            params["collection__is_active"] = is_active
        if collection_acron_list:
            params["collection__acron3__in"] = collection_acron_list
        for item in self.scielojournal_set.select_related("collection").filter(**params):
            yield item.collection

    def get_legacy_keys(self, collection_acron_list=None, is_active=None, allow_export_to_am=None):
        """
        Retorna legacy_keys de SciELOJournal, um por coleção.

        A exportação do periódico na coleção está bloqueada se o AMJournal
        correspondente tem allow_export_to_am=False; periódico sem AMJournal
        (criado no core) pode ser exportado.

        Raises:
            LegacyKeysNotFoundError: sem SciELOJournal nas coleções solicitadas
            LegacyKeysExportNotAllowedError: allow_export_to_am=True e a
                exportação está bloqueada em todas as coleções solicitadas
        """
        params = {}
        if collection_acron_list:
            params["collection__acron3__in"] = collection_acron_list
        if is_active:
            params["collection__is_active"] = bool(is_active)
        items = self.scielojournal_set.select_related("collection").filter(
            **params
        ).exclude(collection__isnull=True)
        if not items.exists():
            raise LegacyKeysNotFoundError(self, collection_acron_list, is_active)
        if allow_export_to_am is not None:
            items = items.annotate(
                am_export_blocked=Exists(
                    AMJournal.objects.filter(
                        collection=OuterRef("collection"),
                        pid=OuterRef("issn_scielo"),
                        allow_export_to_am=False,
                    )
                )
            ).filter(am_export_blocked=not allow_export_to_am)
            if allow_export_to_am and not items.exists():
                raise LegacyKeysExportNotAllowedError(self, collection_acron_list)
        data = {}
        for item in items:
            data[item.collection.acron3] = item.legacy_keys
        return list(data.values())

    def _add_institution_history(
        self,
        institution_class,
        history_class,
        user,
        original_data=None,
        organization=None,
        initial_date=None,
        final_date=None,
        location=None,
        raw_institution_name=None,
        raw_country_name=None,
        raw_country_code=None,
        raw_state_name=None,
        raw_state_acron=None,
        raw_city_name=None,
    ):
        """Adiciona instituição usando InstitutionHistory genérico."""
        if not original_data and not organization:
            raise ValueError("Either original_data or organization must be provided")

        created_institution = None
        if original_data:
            # Cria/busca a Institution baseado nos dados originais
            created_institution = institution_class.get_or_create(
                name=original_data,
                acronym=None,
                level_1=None,
                level_2=None,
                level_3=None,
                user=user,
                location=location,
                official=None,
                is_official=None,
                url=None,
                institution_type=None,
            )

        # Cria/busca o InstitutionHistory
        institution_history = history_class.get_or_create(
            institution=created_institution,
            initial_date=initial_date,
            final_date=final_date,
            user=user,
        )
        institution_history.journal = self
        institution_history.organization = organization
        
        # Populate RawOrganizationMixin fields
        institution_history.raw_text = original_data
        institution_history.raw_institution_name = raw_institution_name

        if raw_country_code and raw_country_name:
            institution_history.raw_country_name = raw_country_name
            institution_history.raw_country_code = raw_country_code
        elif raw_country_name or raw_country_code:
            raw_country = raw_country_name or raw_country_code
            if raw_country.upper() == raw_country and len(raw_country) == 2:
                institution_history.raw_country_code = raw_country
            else:
                institution_history.raw_country_name = raw_country

        if raw_state_acron and raw_state_name:
            institution_history.raw_state_name = raw_state_name
            institution_history.raw_state_acron = raw_state_acron
        elif raw_state_name or raw_state_acron:
            raw_state = raw_state_name or raw_state_acron
            if raw_state.upper() == raw_state and len(raw_state) == 2:
                institution_history.raw_state_acron = raw_state
            else:
                institution_history.raw_state_name = raw_state

        institution_history.raw_city_name = raw_city_name
        
        institution_history.save()
        return institution_history

    def add_publisher(
        self,
        user,
        organization=None,
        original_data=None,
        initial_date=None,
        final_date=None,
        location=None,
        raw_institution_name=None,
        raw_country_name=None,
        raw_country_code=None,
        raw_state_name=None,
        raw_state_acron=None,
        raw_city_name=None,
    ):
        """Adiciona publisher usando PublisherHistory."""
        return self._add_institution_history(
            institution_class=Publisher,
            history_class=PublisherHistory,
            user=user,
            organization=organization,
            original_data=original_data,
            initial_date=initial_date,
            final_date=final_date,
            location=location,
            raw_institution_name=raw_institution_name,
            raw_country_name=raw_country_name,
            raw_country_code=raw_country_code,
            raw_state_name=raw_state_name,
            raw_state_acron=raw_state_acron,
            raw_city_name=raw_city_name,
        )

    def add_owner(
        self,
        user,
        organization=None,
        original_data=None,
        initial_date=None,
        final_date=None,
        location=None,
        raw_institution_name=None,
        raw_country_name=None,
        raw_country_code=None,
        raw_state_name=None,
        raw_state_acron=None,
        raw_city_name=None,
    ):
        """Adiciona owner usando OwnerHistory."""
        return self._add_institution_history(
            institution_class=Owner,
            history_class=OwnerHistory,
            user=user,
            organization=organization,
            original_data=original_data,
            initial_date=initial_date,
            final_date=final_date,
            location=location,
            raw_institution_name=raw_institution_name,
            raw_country_name=raw_country_name,
            raw_country_code=raw_country_code,
            raw_state_name=raw_state_name,
            raw_state_acron=raw_state_acron,
            raw_city_name=raw_city_name,
        )

    def add_sponsor(
        self,
        user,
        organization=None,
        original_data=None,
        initial_date=None,
        final_date=None,
        location=None,
        raw_institution_name=None,
        raw_country_name=None,
        raw_country_code=None,
        raw_state_name=None,
        raw_state_acron=None,
        raw_city_name=None,
    ):
        """Adiciona sponsor usando SponsorHistory."""
        return self._add_institution_history(
            institution_class=Sponsor,
            history_class=SponsorHistory,
            user=user,
            organization=organization,
            original_data=original_data,
            initial_date=initial_date,
            final_date=final_date,
            location=location,
            raw_institution_name=raw_institution_name,
            raw_country_name=raw_country_name,
            raw_country_code=raw_country_code,
            raw_state_name=raw_state_name,
            raw_state_acron=raw_state_acron,
            raw_city_name=raw_city_name,
        )

    def add_copyright_holder(
        self,
        user,
        organization=None,
        original_data=None,
        initial_date=None,
        final_date=None,
        location=None,
        raw_institution_name=None,
        raw_country_name=None,
        raw_country_code=None,
        raw_state_name=None,
        raw_state_acron=None,
        raw_city_name=None,
    ):
        """Adiciona copyright_holder usando CopyrightHolderHistory."""
        return self._add_institution_history(
            institution_class=CopyrightHolder,
            history_class=CopyrightHolderHistory,
            user=user,
            organization=organization,
            original_data=original_data,
            initial_date=initial_date,
            final_date=final_date,
            location=location,
            raw_institution_name=raw_institution_name,
            raw_country_name=raw_country_name,
            raw_country_code=raw_country_code,
            raw_state_name=raw_state_name,
            raw_state_acron=raw_state_acron,
            raw_city_name=raw_city_name,
        )


class FileOpenScience(Orderable, FileWithLang, CommonControlField):
    journal = ParentalKey(
        Journal, on_delete=models.SET_NULL, related_name="open_science_form_files", null=True
    )
    file = models.ForeignKey(
        "wagtaildocs.Document",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        verbose_name=_("File"),
        help_text=mark_safe(
            _(
                """Suggested form: <a target='_blank' href='https://wp.scielo.org/wp-content/uploads/Formulario-de-Conformidade-Ciencia-Aberta.docx'>https://wp.scielo.org/wp-content/uploads/Formulario-de-Conformidade-Ciencia-Aberta.docx</a>"""
            )
        ),
        related_name="+",
    )


class JournalEmail(Orderable):
    journal = ParentalKey(
        Journal, on_delete=models.SET_NULL, related_name="journal_email", null=True
    )
    email = models.EmailField()


class Mission(Orderable, RichTextWithLanguage, CommonControlField):
    journal = ParentalKey(
        Journal, on_delete=models.SET_NULL, related_name="mission", null=True
    )

    class Meta:
        indexes = [
            models.Index(
                fields=[
                    "journal",
                ]
            ),
            models.Index(
                fields=[
                    "language",
                ]
            ),
        ]

    @property
    def data(self):
        d = {}

        if self.journal:
            d.update(self.journal.data)

        return d

    @classmethod
    def get(
        cls,
        journal,
        language,
    ):
        if journal and language:
            return cls.objects.filter(journal=journal, language=language)
        raise MissionGetError("Mission.get requires journal and language parameters")

    @classmethod
    def create_or_update(
        cls,
        user,
        journal,
        language,
        mission_rich_text,
    ):
        if not mission_rich_text:
            raise MissionCreateOrUpdateError(
                "Mission.create_or_update requires mission_rich_text parameter"
            )
        try:
            obj = cls.get(journal, language)
            obj.updated_by = user
        except IndexError:
            obj = cls()
            obj.creator = user
        except (MissionGetError, cls.MultipleObjectsReturned) as e:
            raise MissionCreateOrUpdateError(
                _("Unable to create or update journal {}").format(e)
            )
        obj.rich_text = mission_rich_text or obj.rich_text
        obj.language = language or obj.language
        obj.journal = journal or obj.journal
        obj.save()
        return obj


class OwnerHistory(Orderable, ClusterableModel, RawOrganizationMixin, BaseHistoryItem):
    journal = ParentalKey(
        Journal, on_delete=models.SET_NULL, related_name="owner_history", null=True
    )
    institution = models.ForeignKey(
        Owner,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        help_text=HELP_TEXT_INSTITUTION,
    )
    organization = models.ForeignKey(
        Organization,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        help_text=HELP_TEXT_ORGANIZATION,
    )

    base_form_class = CoreAdminModelForm

    panels = [AutocompletePanel("organization")] + RawOrganizationMixin.panels

    @classmethod
    def get_org_level_model(cls):
        return OrgLevelOwner


class PublisherHistory(Orderable, ClusterableModel, RawOrganizationMixin, BaseHistoryItem):
    journal = ParentalKey(
        Journal, on_delete=models.SET_NULL, related_name="publisher_history", null=True
    )
    institution = models.ForeignKey(
        Publisher,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        help_text=HELP_TEXT_INSTITUTION,
    )
    organization = models.ForeignKey(
        Organization,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        help_text=HELP_TEXT_ORGANIZATION,
    )

    base_form_class = CoreAdminModelForm

    panels = [AutocompletePanel("organization")] + RawOrganizationMixin.panels

    @classmethod
    def get_org_level_model(cls):
        return OrgLevelPublisher


class SponsorHistory(Orderable, ClusterableModel, RawOrganizationMixin, BaseHistoryItem):
    journal = ParentalKey(
        Journal, on_delete=models.SET_NULL, null=True, related_name="sponsor_history"
    )
    institution = models.ForeignKey(
        Sponsor,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        help_text=HELP_TEXT_INSTITUTION,
    )
    organization = models.ForeignKey(
        Organization,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        help_text=HELP_TEXT_ORGANIZATION,
    )

    base_form_class = CoreAdminModelForm

    panels = [AutocompletePanel("organization")] + RawOrganizationMixin.panels

    @classmethod
    def get_org_level_model(cls):
        return OrgLevelSponsor


class CopyrightHolderHistory(Orderable, ClusterableModel, RawOrganizationMixin, BaseHistoryItem):
    journal = ParentalKey(
        Journal,
        on_delete=models.SET_NULL,
        null=True,
        related_name="copyright_holder_history",
    )
    institution = models.ForeignKey(
        CopyrightHolder,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        help_text=HELP_TEXT_INSTITUTION,
    )
    organization = models.ForeignKey(
        Organization,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        help_text=HELP_TEXT_ORGANIZATION,
    )

    base_form_class = CoreAdminModelForm

    panels = [AutocompletePanel("organization")] + RawOrganizationMixin.panels

    @classmethod
    def get_org_level_model(cls):
        return OrgLevelCopyrightHolder


class JournalSocialNetwork(Orderable, SocialNetwork):
    page = ParentalKey(
        Journal,
        on_delete=models.SET_NULL,
        related_name="social_networks",
        null=True,
    )


class OpenData(Orderable, RichTextWithLanguage, CommonControlField):
    rich_text = RichTextField(
        null=True,
        blank=True,
        help_text=mark_safe(
            _(
                """Refers to sharing data, codes, methods and other materials used and
            resulting from research that are usually the basis of the texts of articles published by journals.
            Guide: <a target='_blank' href='https://wp.scielo.org/wp-content/uploads/Guia_TOP_pt.pdf'>https://wp.scielo.org/wp-content/uploads/Guia_TOP_pt.pdf</a>"""
            )
        ),
    )
    journal = ParentalKey(
        Journal, on_delete=models.SET_NULL, related_name="open_data", null=True
    )


class OpenAccess(Orderable, RichTextWithLanguage, CommonControlField):
    rich_text = RichTextField(
        null=True,
        blank=True,
        help_text=_(
            """Open access refers to the practice of making research publications freely available to the public without subscription or payment barriers. 
            This ensures that research findings are accessible to anyone with an internet connection, promoting the dissemination of knowledge and fostering collaboration and innovation."""
        ),
    )
    journal = ParentalKey(
        Journal, on_delete=models.SET_NULL, related_name="open_access_text", null=True
    )


class Preprint(Orderable, RichTextWithLanguage, CommonControlField):
    rich_text = RichTextField(
        null=True,
        blank=True,
        help_text=_(
            """A preprint is defined as a manuscript ready for submission to a journal that is deposited
            with trusted preprint servers before or in parallel with submission to a journal.
            This practice joins that of continuous publication as mechanisms to speed up research communication.
            Preprints share with journals the originality in the publication of articles and inhibit the use of
            the double-blind procedure in the evaluation of manuscripts.
            The use of preprints is an option and choice of the authors and it is up to the journals to adapt
            their policies to accept the submission of manuscripts previously deposited in a preprints server
            recognized by the journal."""
        ),
    )
    journal = ParentalKey(
        Journal, on_delete=models.SET_NULL, related_name="preprint", null=True
    )


class History(Orderable, RichTextWithLanguage, CommonControlField):
    rich_text = RichTextField(
        null=True,
        blank=True,
        help_text=_(
            "Insert here a brief history with events and milestones in the trajectory of the journal"
        ),
    )
    journal = ParentalKey(
        Journal, on_delete=models.SET_NULL, related_name="history", null=True
    )


class Focus(Orderable, RichTextWithLanguage, CommonControlField):
    rich_text = RichTextField(
        null=True,
        blank=True,
        help_text=_("Insert here the focus and scope of the journal"),
    )
    journal = ParentalKey(
        Journal, on_delete=models.SET_NULL, related_name="focus", null=True
    )


class Review(Orderable, RichTextWithLanguage, CommonControlField):
    rich_text = RichTextField(
        null=True, blank=True, help_text=_("Brief description of the review flow")
    )
    journal = ParentalKey(
        Journal, on_delete=models.SET_NULL, related_name="peer_review", null=True
    )


class Ecommittee(Orderable, RichTextWithLanguage, CommonControlField):
    rich_text = RichTextField(
        null=True,
        blank=True,
        help_text=_(
            """Authors must attach a statement of approval from the ethics committee of
            the institution responsible for approving the research"""
        ),
    )
    journal = ParentalKey(
        Journal, on_delete=models.SET_NULL, related_name="ethics_committee", null=True
    )


class Copyright(Orderable, RichTextWithLanguage, CommonControlField):
    rich_text = RichTextField(
        null=True,
        blank=True,
        help_text=_("""Describe the policy used by the journal on copyright issues.
            We recommend that this section be in accordance with the recommendations of the SciELO criteria,
            item 5.2.10.1.2. - Copyright"""),
    )
    journal = ParentalKey(
        Journal, on_delete=models.SET_NULL, related_name="copyright", null=True
    )


class WebsiteResponsibility(Orderable, RichTextWithLanguage, CommonControlField):
    rich_text = RichTextField(
        null=True,
        blank=True,
        help_text=_(
            """EX. DOAJ: Copyright terms applied to posted content must be clearly stated and separate
            from copyright terms applied to the website"""
        ),
    )
    journal = ParentalKey(
        Journal,
        on_delete=models.SET_NULL,
        related_name="website_responsibility",
        null=True,
    )


class AuthorResponsibility(Orderable, RichTextWithLanguage, CommonControlField):
    rich_text = RichTextField(
        null=True,
        blank=True,
        help_text=_(
            """The author's declaration of responsibility for the content published in
            the journal that owns the copyright Ex. DOAJ: The terms of copyright must not contradict
            the terms of the license or the terms of the open access policy. "All rights reserved" is
            never appropriate for open access content"""
        ),
    )
    journal = ParentalKey(
        Journal,
        on_delete=models.SET_NULL,
        related_name="author_responsibility",
        null=True,
    )


class Policies(Orderable, RichTextWithLanguage, CommonControlField):
    rich_text = RichTextField(
        null=True,
        blank=True,
        help_text=mark_safe(
            _(
                """Describe here how the journal will deal with ethical issues and/or
            issues that may damage the journal's reputation. What is the journal's position regarding
            the retraction policy that the journal will adopt in cases of misconduct.
            Best practice guide: <a target='_blank'
            href='https://wp.scielo.org/wp-content/uploads/Guia-de-Boas-Praticas-para-o-Fortalecimento-da-Etica-na-Publicacao-Cientifica.pdf'>
            https://wp.scielo.org/wp-content/uploads/Guia-de-Boas-Praticas-para-o-Fortalecimento-da-Etica-na-Publicacao-Cientifica.pdf</a>"""
            )
        ),
    )
    journal = ParentalKey(
        Journal, on_delete=models.SET_NULL, related_name="policies", null=True
    )


class ConflictPolicy(Orderable, RichTextWithLanguage, CommonControlField):
    """
    Política sobre Conflito de Interesses
    """

    journal = ParentalKey(
        Journal, on_delete=models.SET_NULL, related_name="conflict_policy", null=True
    )


class CrossmarkPolicy(Orderable, RichTextWithLanguage, CommonControlField):
    """
    Update Policy (Crossmark) - policies for correction, retraction, withdrawal
    and other update types registered with Crossmark.
    """
    doi = models.CharField(
        max_length=255,
        null=True,
        blank=True,
    )
    is_active = models.BooleanField(
        verbose_name=_("Crossmark DOI is active"),
        default=False,
        help_text=_(
            "Indicates whether the crossmark policy DOI page is active"
        ),
    )
    url = models.URLField(
        _("Policy URL"),
        null=False,
        blank=False,
        help_text=_(
            "URL of the policy page describing how the journal handles this type of update"
        ),
    )
    journal = ParentalKey(
        Journal, on_delete=models.CASCADE, related_name="crossmark_policy", null=False
    )

    base_form_class = CoreAdminModelForm

    panels = [
        FieldPanel("doi"),
        FieldPanel("is_active"),
        AutocompletePanel("language"),
        FieldPanel("rich_text"),
        FieldPanel("url"),
    ]

    class Meta:
        verbose_name = _("Crossmark Policy")
        verbose_name_plural = _("Crossmark Policies")


class SimilarityVerificationSoftwareAdoption(
    Orderable, RichTextWithLanguage, CommonControlField
):
    journal = ParentalKey(
        Journal, on_delete=models.SET_NULL, related_name="software_adoption", null=True
    )
    rich_text = RichTextField(
        null=True,
        blank=True,
        help_text=_(
            """Please describe here if the journal uses any similarity verification software. Describe the policy. What cases are checked?
            At what stage in the workflow are manuscripts verified?"""
        ),
        verbose_name=_("Similarity erification software"),
    )
    policy_description = RichTextField(
        null=True,
        blank=True,
        help_text=_(
            "Describe the policy. Which cases are verified? At what point in the workflow are the manuscripts checked?"
        ),
    )
    software = models.TextField(
        blank=True, null=True, help_text=_("Write the name of the software used.")
    )
    url_software = models.TextField(
        blank=True, null=True, help_text=_("Write the link of the software used.")
    )

    panels = [
        AutocompletePanel("language"),
        FieldPanel("rich_text"),
        FieldPanel("policy_description"),
        FieldPanel("software"),
        FieldPanel("url_software"),
    ]


class GenderIssues(Orderable, RichTextWithLanguage, CommonControlField):
    journal = ParentalKey(
        Journal, on_delete=models.SET_NULL, related_name="gender_issues", null=True
    )
    rich_text = RichTextField(
        null=True,
        blank=True,
        help_text=_(
            "Describe how your journal considers gender diversity in the group of authors, editorial board, and reviewers."
        ),
    )


class FeeCharging(Orderable, RichTextWithLanguage, CommonControlField):
    journal = ParentalKey(
        Journal, on_delete=models.SET_NULL, related_name="fee_charging", null=True
    )
    coin = models.CharField(
        max_length=3,
        null=True,
        blank=True,
        choices=choices.COINS,
    )
    fee_charge = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        blank=True,
        null=True,
    )
    rich_text = RichTextField(
        _("Concepts"),
        null=True,
        blank=True,
        help_text=mark_safe(
            _(
                """Please describe any charges to authors related to the submission or publication of works.
        For article publication: Clearly state when no fees are charged.
        Under what circumstances are charges applicable? Are there any discounts?
        SciELO Statement on Financial Sustainability: <a target='_blank'
            href='https://mailchi.mp/scielo/declaracao-sobre-sustentabilidade'>
            https://mailchi.mp/scielo/declaracao-sobre-sustentabilidade</a>
        """
            )
        ),
    )
    panels = [
        AutocompletePanel("language"),
        FieldPanel("coin"),
        FieldPanel("fee_charge"),
        FieldPanel("rich_text"),
    ]


class AcceptedDocumentTypes(Orderable, RichTextWithLanguage, CommonControlField):
    journal = ParentalKey(
        Journal,
        on_delete=models.SET_NULL,
        related_name="accepted_document_types",
        null=True,
    )
    rich_text = RichTextField(
        null=True,
        blank=True,
        help_text=_(
            """Describe the types of documents that can be submitted to the journal.
                    Provide information regarding the positioning related to preprint submissions.
                    Examples: Original Article, Review Article, Preprints and etc."""
        ),
    )


class AuthorsContributions(Orderable, RichTextWithLanguage, CommonControlField):
    journal = ParentalKey(
        Journal,
        on_delete=models.SET_NULL,
        related_name="authors_contributions",
        null=True,
    )
    rich_text = RichTextField(
        null=True,
        blank=True,
        help_text=mark_safe(
            _("""Description of how authors contributions should be specified.
        Does it use any taxonomy? If yes, which one?
        Does the article text explicitly state the authors contributions?
        Preferably, use the CREDiT taxonomy structure: <a target='_blank'
            href='https://casrai.org/credit/'>https://casrai.org/credit/</a>
        """)
        ),
    )


class PreparingManuscript(Orderable, RichTextWithLanguage, CommonControlField):
    journal = ParentalKey(
        Journal,
        on_delete=models.SET_NULL,
        related_name="preparing_manuscript",
        null=True,
    )
    rich_text = RichTextField(
        null=True,
        blank=True,
        help_text=_(
            """Specify how authors should present their research and explain why the work is suitable for publication in the journal."""
        ),
    )


class DigitalAssets(Orderable, RichTextWithLanguage, CommonControlField):
    journal = ParentalKey(
        Journal, on_delete=models.SET_NULL, related_name="digital_assets", null=True
    )
    rich_text = RichTextField(
        null=True,
        blank=True,
        help_text=_(
            """Please describe how tables, charts, figures, illustrations, maps, diagrams, and other digital assets in the documents should be presented for publication in the journal. It is important to specify technical details such as format, resolution, size, etc."""
        ),
    )


class CitationsAndReferences(Orderable, RichTextWithLanguage, CommonControlField):
    journal = ParentalKey(
        Journal,
        on_delete=models.SET_NULL,
        related_name="citations_and_references",
        null=True,
    )
    rich_text = RichTextField(
        null=True,
        blank=True,
        help_text=_(
            """Describe the citation and referencing style used by the journal. Provide examples of document types according to the style."""
        ),
    )


class SuppDocsRequiredForSubmission(
    Orderable, RichTextWithLanguage, CommonControlField
):
    journal = ParentalKey(
        Journal,
        on_delete=models.SET_NULL,
        related_name="supp_docs_submission",
        null=True,
    )
    rich_text = RichTextField(
        null=True,
        blank=True,
        help_text=_(
            """Describe any supplementary documents requested from authors during manuscript submission. Examples may include Open Science Compliance Form, authors' agreement statement, ethics committee approval form, etc."""
        ),
    )


class FinancingStatement(Orderable, RichTextWithLanguage, CommonControlField):
    journal = ParentalKey(
        Journal,
        on_delete=models.SET_NULL,
        related_name="financing_statement",
        null=True,
    )
    rich_text = RichTextField(
        null=True,
        blank=True,
        # TODO
        # Criar help_text
        help_text=_("""???"""),
    )


class Acknowledgements(Orderable, RichTextWithLanguage, CommonControlField):
    journal = ParentalKey(
        Journal, on_delete=models.SET_NULL, related_name="acknowledgements", null=True
    )
    rich_text = RichTextField(
        null=True, blank=True, help_text=_("""Describe the acknowledgments.""")
    )


class AdditionalInformation(Orderable, RichTextWithLanguage, CommonControlField):
    journal = ParentalKey(
        Journal,
        on_delete=models.SET_NULL,
        related_name="additional_information",
        null=True,
    )
    rich_text = RichTextField(
        null=True,
        blank=True,
        help_text=_("""Free field for entering additional information or data."""),
    )


class DigitalPreservation(ClusterableModel, RichTextWithLanguage, CommonControlField):
    journal = ParentalKey(
        Journal,
        on_delete=models.SET_NULL,
        related_name="digital_preservation",
        null=True,
    )


class Ethics(ClusterableModel, RichTextWithLanguage, CommonControlField):
    journal = ParentalKey(
        Journal, on_delete=models.SET_NULL, related_name="ethics", null=True
    )


class ArticleSubmissionFormatCheckList(
    ClusterableModel, RichTextWithLanguage, CommonControlField
):
    rich_text = RichTextField(
        _("Rich Text"),
        null=True,
        blank=True,
        help_text=_("Descreva o teim do check list"),
    )

    def __str__(self):
        remove_tags = re.compile("<.*?>")
        return re.sub(remove_tags, "", self.rich_text)


class ThematicAreaJournal(Orderable, CommonControlField):
    journal = ParentalKey(
        Journal, on_delete=models.SET_NULL, related_name="thematic_area", null=True
    )
    thematic_area = models.ForeignKey(
        ThematicArea, on_delete=models.SET_NULL, blank=True, null=True
    )

    panels = [
        FieldPanel("thematic_area", read_only=True),
    ]


class DigitalPreservationAgency(CommonControlField):
    name = models.TextField(
        verbose_name=_("Name"),
        blank=True,
        null=True,
    )
    acronym = models.CharField(
        max_length=64,
        null=True,
        blank=True,
        verbose_name=_("Acronym"),
    )
    url = models.URLField(
        blank=True,
        null=True,
    )

    autocomplete_search_field = "name"

    def autocomplete_label(self):
        return str(self)

    class Meta:
        verbose_name = _("Digital Preservation Agency")
        verbose_name_plural = _("Digital Preservation Agencies")
        unique_together = [
            (
                "name",
                "acronym",
                "url",
            )
        ]
        indexes = [
            models.Index(
                fields=[
                    "name",
                ]
            ),
            models.Index(
                fields=[
                    "url",
                ]
            ),
        ]

    @classmethod
    def load(cls, user):
        with open(
            "./journal/fixture/digital_preservation_agencies.csv", "r"
        ) as csvfile:
            digital_pa = csv.DictReader(
                csvfile, fieldnames=["name", "acronym", "url"], delimiter=";"
            )
            next(digital_pa)
            for row in digital_pa:
                logging.info(row)
                cls.create_or_update(
                    name=row["name"],
                    acronym=row["acronym"],
                    url=row["url"],
                    user=user,
                )

    @classmethod
    def get(
        cls,
        name,
        url,
        acronym,
    ):
        if not name or not url:
            raise ValueError(
                "DigitalPreservationAgency.get requires name or url parameter"
            )
        return cls.objects.get(name=name, url=url, acronym=acronym)

    @classmethod
    def create(
        cls,
        user,
        name,
        acronym,
        url,
    ):
        try:
            obj = cls()
            obj.creator = user
            obj.acronym = acronym or obj.acronym
            obj.name = name or obj.name
            obj.url = url or obj.url
            obj.save()
            return obj
        except IntegrityError:
            return cls.get(name=name, url=url, acronym=acronym)

    @classmethod
    def create_or_update(
        cls,
        user,
        name,
        acronym,
        url,
    ):
        try:
            return cls.get(name=name, acronym=acronym, url=url)
        except cls.DoesNotExist:
            return cls.create(user, name, acronym, url)

    def __str__(self):
        return f"{self.name} ({self.acronym}) | {self.url}"


class SciELOJournal(CommonControlField, ClusterableModel, SocialNetwork):
    """
    A class used to represent a journal model designed in the SciELO context.

    Attributes
    ----------
    official : official journal class object
        journal model that contains only official data registered in the ISSN.

    Methods
    -------
    TODO
    """

    collection = models.ForeignKey(
        Collection,
        verbose_name=_("Collection"),
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    journal = models.ForeignKey(
        Journal,
        verbose_name=_("Journal"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    journal_acron = models.CharField(
        _("Journal Acronym"),
        max_length=16,
        null=True,
        blank=True,
        validators=[
            RegexValidator(
                regex=r"^[a-z]+$",  # Permite letras minúsculas sem acentos
                message=_("Only lowercase letters are allowed"),
                code="invalid_journal_acron",
            )
        ],
    )
    issn_scielo = models.CharField(
        _("ISSN SciELO"), max_length=9, null=True, blank=True
    )
    status = models.CharField(
        _("Status"), max_length=12, choices=choices.STATUS, null=True, blank=True
    )
    show_structured_editorial_board = models.BooleanField(
        _("Show the member records on the website"),
        default=False,
        help_text=_(
            "If unchecked, the website shows the page collected from the classic website"
        ),
    )
    show_structured_author_instructions = models.BooleanField(
        _("Show the instructions by topic on the website"),
        default=False,
        help_text=_(
            "If unchecked, the website shows the page collected from the classic website"
        ),
    )

    base_form_class = SciELOJournalModelForm

    autocomplete_search_field = "journal_acron"

    def autocomplete_label(self):
        return str(self)

    class Meta:
        ordering = ["journal__title"]

        verbose_name = _("SciELO Journal")
        verbose_name_plural = _("SciELO Journals")
        indexes = [
            models.Index(
                fields=[
                    "collection",
                    "journal_acron",
                ]
            ),
            models.Index(
                fields=[
                    "collection",
                    "issn_scielo",
                ]
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["collection", "journal_acron"],
                name="unique_scielojournal_collection_journal_acron",
                violation_error_message=_(
                    "This acronym is already used in this collection."
                ),
            ),
            models.UniqueConstraint(
                fields=["collection", "issn_scielo"],
                name="unique_scielojournal_collection_issn_scielo",
                violation_error_message=_(
                    "This ISSN is already registered in this collection."
                ),
            ),
        ]

    def __unicode__(self):
        return f"{self.collection} {self.journal_acron or self.issn_scielo}"

    def __str__(self):
        return f"{self.collection} {self.journal_acron or self.issn_scielo}"

    # periódico antes da coleção; issn_scielo e journal_acron são preenchidos
    # ao selecionar o periódico (journal/js/scielojournal_form.js)
    panels_scielo_journal = [
        AutocompletePanel("journal"),
        AutocompletePanel("collection"),
        FieldPanel("journal_acron", widget=JournalAcronInput()),
        FieldPanel("issn_scielo", widget=TextInput(attrs={"readonly": True})),
        FieldPanel("status"),
    ]

    panels_journal_history = [
        InlinePanel("journal_history", label=_("Journal History"), min_num=1),
    ]

    edit_handler = TabbedInterface(
        [
            ObjectList(panels_scielo_journal, heading=_("SciELO Journal")),
            ObjectList(panels_journal_history, heading=_("Journal History")),
        ]
    )

    @classmethod
    def get(
        cls,
        collection,
        issn_scielo=None,
        journal_acron=None,
    ):
        if not collection:
            raise SciELOJournalGetError(
                "SciELOJournal.get requires collection parameter"
            )
        if issn_scielo:
            return cls.objects.get(collection=collection, issn_scielo=issn_scielo)
        if journal_acron:
            return cls.objects.get(collection=collection, journal_acron=journal_acron)
        raise SciELOJournalGetError(
            "SciELOJournal.get requires issn_scielo or journal_acron parameter"
        )

    @classmethod
    def create_or_update(
        cls,
        user,
        collection,
        issn_scielo=None,
        journal_acron=None,
        journal=None,
        code_status=None,
    ):
        try:
            obj = cls.get(
                collection, issn_scielo=issn_scielo, journal_acron=journal_acron
            )
            obj.updated_by = user
        except cls.DoesNotExist:
            obj = cls()
            obj.creator = user
        except (SciELOJournalGetError, cls.MultipleObjectsReturned) as e:
            raise SciELOJournalCreateOrUpdateError(
                _("Unable to create or update SciELO journal {}").format(e)
            )
        obj.issn_scielo = issn_scielo or obj.issn_scielo
        obj.journal_acron = journal_acron or obj.journal_acron
        obj.collection = collection or obj.collection
        obj.journal = journal or obj.journal
        obj.status = code_status or obj.status
        obj.save()
        return obj

    @staticmethod
    def get_issn_scielo_from_journal(journal):
        """ISSN eletrônico do periódico ou, na falta dele, o impresso."""
        official = journal and journal.official
        return official and (official.issn_electronic or official.issn_print) or None

    @classmethod
    def suggest_journal_acron(cls, journal):
        """
        Acrônimo usado pelo periódico em outra coleção; senão acronym_letters;
        senão as iniciais do título.
        """
        if not journal:
            return ""
        acron = (
            cls.objects.filter(journal=journal, journal_acron__isnull=False)
            .exclude(journal_acron="")
            .values_list("journal_acron", flat=True)
            .first()
        ) or journal.acronym_letters
        if not acron:
            words = re.findall(r"\w+", journal.short_title or journal.title or "")
            words = [w for w in words if len(w) > 3] or words
            acron = "".join(w[0] for w in words) if len(words) > 1 else "".join(words)
        acron = unicodedata.normalize("NFKD", acron).encode("ascii", "ignore")
        return re.sub(r"[^a-z]", "", acron.decode().lower())[:16]

    @property
    def legacy_keys(self):
        return {
            "collection": self.collection,
            "collection_acron": self.collection.acron3,
            "pid": self.issn_scielo,
            "journal_acron": self.journal_acron,
        }

    @property
    def scielo_url(self):
        domain = ""
        if self.collection and self.collection.domain:
            domain = self.collection.domain
        if not domain:
            return ""
        return (
            f"{domain.rstrip('/')}/scielo.php?script=sci_serial"
            f"&pid={self.issn_scielo or ''}&lng=en"
        )

    @property
    def owner_name(self):
        if not self.journal:
            return ""
        for name in self.journal.owner_names:
            if name:
                return name
        return ""

    def as_export_dict(self):
        title = ""
        if self.journal and self.journal.title:
            title = self.journal.title
        return {
            "title": title,
            "scielo_url": self.scielo_url,
            "owner": self.owner_name,
        }

    @property
    def pid(self):
        return self.issn_scielo


class JournalParallelTitle(TextWithLang):
    official_journal = ParentalKey(
        OfficialJournal,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="parallel_title",
    )

    panels = [
        FieldPanel("text"),
        AutocompletePanel("language"),
    ]

    class Meta:
        unique_together = ("official_journal", "text", "language")

    def __unicode__(self):
        return "%s (%s)" % (self.text, self.language)

    def __str__(self):
        return "%s (%s)" % (self.text, self.language)

    @classmethod
    def get(cls, official_journal, text, language=None):
        """
        Recupera um JournalParallelTitle existente, tratando múltiplos objetos.
        
        Args:
            official_journal: Instância do OfficialJournal
            text: Texto do título paralelo
            language: Idioma do título (opcional)
            
        Returns:
            JournalParallelTitle: Primeiro objeto encontrado
            
        Raises:
            cls.DoesNotExist: Se nenhum objeto for encontrado
        """
        try:
            return cls.objects.get(
                official_journal=official_journal,
                text=text,
                language=language
            )
        except cls.MultipleObjectsReturned:
            # Se houver múltiplos objetos, pega o primeiro e remove os duplicados
            obj = cls.objects.filter(
                official_journal=official_journal,
                text=text,
                language=language
            ).first()
            
            # Remove os duplicados
            cls.objects.filter(
                official_journal=official_journal,
                text=text,
                language=language
            ).exclude(id=obj.id).delete()
            
            return obj

    @classmethod
    def create(cls, official_journal, text, language=None, user=None):
        """
        Cria um novo JournalParallelTitle, removendo duplicados se existirem.
        
        Args:
            official_journal: Instância do OfficialJournal
            text: Texto do título paralelo
            language: Idioma do título (opcional)
            user: Usuário criador (opcional)
            
        Returns:
            JournalParallelTitle: Objeto criado
        """
        # Remove duplicados existentes
        cls.objects.filter(
            official_journal=official_journal,
            text=text,
            language=language
        ).delete()
        
        obj = cls(
            official_journal=official_journal,
            text=text,
            language=language
        )
        if user:
            obj.creator = user
        obj.save()
        return obj

    @classmethod
    def create_or_update(cls, official_journal, text, language=None, user=None):
        """
        Cria ou atualiza um JournalParallelTitle.
        
        Args:
            official_journal: Instância do OfficialJournal
            text: Texto do título paralelo
            language: Idioma do título (opcional)
            user: Usuário (opcional)
            
        Returns:
            JournalParallelTitle: Objeto criado ou atualizado
        """
        try:
            # Tenta recuperar objeto existente
            obj = cls.get(official_journal=official_journal, text=text, language=language)
            
            # Atualiza campos se necessário
            if user and not obj.creator:
                obj.creator = user
            if user:
                obj.updated_by = user
            obj.save()
            
            return obj
        except cls.DoesNotExist:
            # Cria novo objeto se não existir
            return cls.create(
                official_journal=official_journal,
                text=text, 
                language=language,
                user=user
            )


class SubjectDescriptor(CommonControlField):
    value = models.CharField(max_length=255, null=True, blank=True, unique=True)

    autocomplete_search_field = "value"

    def autocomplete_label(self):
        return str(self)

    def __str__(self):
        return f"{self.value}"

    class Meta:
        ordering = ["value"]
        indexes = [
            models.Index(
                fields=[
                    "value",
                ]
            )
        ]

    @classmethod
    def get(
        cls,
        value,
    ):
        if not value:
            return None
        try:
            return cls.objects.get(value=value)
        except cls.MultipleObjectsReturned:
            return cls.objects.filter(value=value).first()

    @classmethod
    def create(
        cls,
        value,
        user,
    ):
        try:
            obj = cls(value=value, creator=user)
            obj.save()
            return obj
        except IntegrityError:
            return cls.get(value=value)

    @classmethod
    def get_or_create(
        cls,
        value,
        user,
    ):
        try:
            return cls.get(value=value)
        except cls.DoesNotExist:
            return cls.create(value=value, user=user)


class Subject(CommonControlField):
    code = models.CharField(max_length=30, null=True, blank=True)
    value = models.CharField(max_length=100, null=True, blank=True)

    autocomplete_search_field = "value"

    class Meta:
        indexes = [
            models.Index(
                fields=[
                    "value",
                ]
            ),
            models.Index(
                fields=[
                    "code",
                ]
            ),
        ]

    def autocomplete_label(self):
        return str(self)

    def __str__(self):
        return f"{self.value}"

    @classmethod
    def load(cls, user):
        if not cls.objects.exists():
            for item in choices.STUDY_AREA:
                code, _ = item
                cls.create_or_update(
                    code=code,
                    user=user,
                )

    @classmethod
    def get(cls, code):
        if not code:
            raise ValueError("Subject.get requires code parameter")
        return cls.objects.get(code=code)

    @classmethod
    def create_or_update(
        cls,
        code,
        user,
    ):
        try:
            obj = cls.get(code=code)
        except cls.DoesNotExist:
            obj = cls()
            obj.code = code
            obj.creator = user
        except SubjectCreationOrUpdateError as e:
            raise SubjectCreationOrUpdateError(code=code, message=e)

        obj.value = dict(choices.STUDY_AREA).get(code) or obj.value
        obj.updated = user
        obj.save()
        return obj


class WebOfKnowledge(CommonControlField):
    code = models.CharField(max_length=8, null=True, blank=True)
    value = models.CharField(max_length=100, null=True, blank=True)

    autocomplete_search_field = "value"

    def autocomplete_label(self):
        return str(self)

    def __str__(self):
        return f"{self.code} - {self.value}"

    @classmethod
    def load(cls, user):
        if not cls.objects.exists():
            for item in choices.WOS_DB:
                code, _ = item
                cls.create_or_update(code=code, user=user)

    @classmethod
    def get(cls, code):
        if not code:
            raise ValueError("WebOfKnowledge.get requires code parameter")
        return cls.objects.get(code=code)

    @classmethod
    def create_or_update(
        cls,
        code,
        user,
    ):
        try:
            obj = cls.get(code=code)
        except cls.DoesNotExist:
            obj = cls()
            obj.code = code
            obj.creator = user
        except WosdbCreationOrUpdateError as e:
            raise WosdbCreationOrUpdateError(code=code, message=e)

        obj.value = dict(choices.WOS_DB).get(code) or obj.value
        obj.updated_by = user
        obj.save()
        return obj


class WebOfKnowledgeSubjectCategory(CommonControlField):
    value = models.CharField(max_length=100, null=True, blank=True)

    autocomplete_search_field = "value"

    def autocomplete_label(self):
        return str(self)

    def __str__(self):
        return f"{self.value}"

    @classmethod
    def load(cls, user):
        if not cls.objects.exists():
            with open("./journal/fixture/subjects_categories_wok.csv", "r") as fp:
                wos_area = fp.readlines()
            for value in wos_area:
                try:
                    cls.get_or_create(value=value.strip(), user=user)
                except Exception as e:
                    logging.exception(e)

    @classmethod
    def get_or_create(cls, value, user):
        try:
            obj = cls.objects.get(value=value)
        except cls.DoesNotExist:
            obj = cls()
            obj.creator = user
            obj.value = value
            obj.save()
        return obj

    class Meta:
        ordering = ["value"]


class Standard(CommonControlField):
    code = models.CharField(max_length=7, null=True, blank=True)
    value = models.TextField(null=True, blank=True)

    def __str__(self):
        return f"{self.code} - {self.value}"

    @classmethod
    def load(cls, user):
        for item in choices.STANDARD:
            code, value = item
            cls.create_or_update(user, code=code, value=value)

    @classmethod
    def get(cls, code):
        if not code:
            raise ValueError("Standard.get requires code parameter")
        return cls.objects.get(code=code)

    @classmethod
    def create_or_update(
        cls,
        user,
        code,
        value=None,
    ):
        try:
            obj = cls.get(code=code)
            obj.updated_by = user
        except cls.DoesNotExist:
            obj = cls()
            obj.code = code
            obj.creator = user

        try:
            obj.value = value or dict(choices.STANDARD).get(code) or obj.value
        except Exception as e:
            pass

        try:
            obj.save()
        except Exception as e:
            raise StandardCreationOrUpdateError(
                f"Unable to create or update Standard {code} {value}. Exception: {type(e)} {e}"
            )
        return obj


class IndexedAt(CommonControlField):
    name = models.TextField(_("Name"), null=True, blank=False)
    acronym = models.TextField(_("Acronym"), null=True, blank=False)
    url = models.URLField(_("URL"), max_length=500, null=True, blank=False)
    description = models.TextField(_("Description"), null=True, blank=False)
    type = models.CharField(
        _("Type"), max_length=20, choices=choices.TYPE, null=True, blank=False
    )

    autocomplete_search_field = "name"

    def autocomplete_label(self):
        return str(self)

    panels = [
        FieldPanel("name"),
        FieldPanel("acronym"),
        FieldPanel("url"),
        FieldPanel("description"),
        FieldPanel("type"),
    ]

    def __str__(self):
        return f"{self.acronym} - {self.name}"

    class Meta:
        ordering = ["name"]

    @classmethod
    def load(cls, user):
        with open("./journal/fixture/index_at.csv", "r") as csvfile:
            indexed_at = csv.DictReader(
                csvfile,
                fieldnames=["name", "acronym", "url", "type", "description"],
                delimiter=",",
            )
            for row in indexed_at:
                logging.info(row)
                cls.create_or_update(
                    name=row["name"],
                    acronym=row["acronym"],
                    url=row["url"],
                    type=row["type"],
                    description=row["description"],
                    user=user,
                )

    @classmethod
    def get(
        cls,
        name,
        acronym,
    ):
        if name:
            return cls.objects.get(name=name)
        if acronym:
            return cls.objects.get(acronym__iexact=acronym)
        raise Exception("IndexedAt.get requires name or acronym paramets")

    @classmethod
    def create_or_update(
        cls,
        user,
        name=None,
        acronym=None,
        description=None,
        url=None,
        type=None,
    ):
        try:
            obj = cls.get(name=name, acronym=acronym)
        except cls.DoesNotExist:
            obj = cls()
            obj.name = name
            obj.acronym = acronym
            obj.creator = user
        except IndexedAtCreationOrUpdateError as e:
            raise IndexedAtCreationOrUpdateError(name=name, acronym=acronym, message=e)

        obj.description = description or obj.description
        obj.url = url or obj.url
        obj.type = dict(choices.TYPE).get(type) if type else obj.type
        obj.updated_by = user
        obj.save()

        return obj


class IndexedAtFile(models.Model):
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


class AdditionalIndexedAt(CommonControlField):
    name = models.TextField(_("Name"), null=True, blank=True)

    @classmethod
    def get(cls, name):
        if name:
            try:
                return cls.objects.get(name=name)
            except cls.MultipleObjectsReturned:
                return cls.objects.filter(name=name).first()
        raise ValueError("AdditionalIndexedAt.get requires name paramenter")

    @classmethod
    def create(
        cls,
        name,
        user,
    ):
        obj = cls()
        obj.name = name
        obj.creator = user
        obj.save()
        return obj

    @classmethod
    def get_or_create(
        cls,
        name,
        user,
    ):
        try:
            return cls.get(name=name)
        except cls.DoesNotExist:
            return cls.create(name=name, user=user)

    autocomplete_search_field = "name"

    def autocomplete_label(self):
        return str(self)

    def __str__(self):
        return f"{self.name}"


class Annotation(CommonControlField):
    journal = ParentalKey(
        Journal, on_delete=models.SET_NULL, related_name="notes", null=True
    )
    notes = models.TextField(_("Notes"), blank=True, null=True)
    creation_date = models.DateField(_("Creation Date"), blank=True, null=True)
    update_date = models.DateField(_("Update Date"), blank=True, null=True)

    def __str__(self):
        return f"{self.notes} - {self.creation_date} - {self.update_date}"

    panels = [
        FieldPanel("notes"),
        FieldPanel("creation_date"),
        FieldPanel("update_date"),
    ]

    @classmethod
    def get(cls, notes, creation_date, update_date):
        if notes and creation_date and update_date:
            return cls.objects.get(
                notes=notes, creation_date=creation_date, update_date=update_date
            )
        raise ValueError(
            "Annotation.get requires notes, creation_date e update_date parameters"
        )

    @classmethod
    def create_or_update(
        cls,
        journal,
        notes,
        creation_date,
        update_date,
        user,
    ):
        try:
            annotation = cls.get(
                notes=notes, creation_date=creation_date, update_date=update_date
            )
        except cls.DoesNotExist:
            annotation = cls()
            annotation.creator = user

        annotation.journal = journal or annotation.journal
        annotation.notes = notes or annotation.notes
        annotation.updated_by = user
        annotation.save()
        return annotation


class JournalHistory(CommonControlField, Orderable):
    scielo_journal = ParentalKey(
        SciELOJournal,
        on_delete=models.SET_NULL,
        related_name="journal_history",
        null=True,
    )

    year = models.CharField(_("Event year"), max_length=4, null=True, blank=True)
    month = models.CharField(
        _("Event month"),
        max_length=2,
        choices=MONTHS,
        null=True,
        blank=True,
    )
    day = models.CharField(_("Event day"), max_length=2, null=True, blank=True)

    event_type = models.CharField(
        _("Event type"),
        null=True,
        blank=True,
        max_length=16,
        choices=choices.JOURNAL_EVENT_TYPE,
    )
    interruption_reason = models.CharField(
        _("Indexing interruption reason"),
        null=True,
        blank=True,
        max_length=16,
        choices=choices.INDEXING_INTERRUPTION_REASON,
    )

    base_form_class = CoreAdminModelForm

    panels = [
        FieldPanel("year"),
        FieldPanel("month"),
        FieldPanel("day"),
        FieldPanel("event_type"),
        FieldPanel("interruption_reason"),
    ]

    class Meta:
        verbose_name = _("Event")
        verbose_name_plural = _("Events")
        indexes = [
            models.Index(
                fields=[
                    "event_type",
                ]
            ),
        ]

    @property
    def data(self):
        d = {
            "event_type": self.event_type,
            "interruption_reason": self.interruption_reason,
            "year": self.year,
            "month": self.month,
            "day": self.day,
        }

        return d

    def __str__(self):
        return f"{self.event_type} {self.interruption_reason} {self.year}/{self.month}/{self.day or '01'}"

    @classmethod
    def am_to_core(
        cls,
        scielo_journal,
        initial_year,
        initial_month,
        initial_day,
        final_year,
        final_month,
        final_day,
        event_type,
        interruption_reason,
    ):
        """
        Funcao para API article meta.
        Atualiza o Type Event de JournalHistory.
        """
        reasons = {
            None: "ceased",
            "not-open-access": "not-open-access",
            "suspended-by-committee": "by-committee",
            "suspended-by-editor": "by-editor",
        }
        obj, _ = cls.objects.update_or_create(
            scielo_journal=scielo_journal,
            year=initial_year,
            month=initial_month,
            day=initial_day,
            defaults={"event_type": "ADMITTED"},
        )

        if final_year and event_type:
            obj, _ = cls.objects.update_or_create(
                scielo_journal=scielo_journal,
                year=final_year,
                month=final_month,
                day=final_day,
                defaults={
                    "event_type": "INTERRUPTED",
                    "interruption_reason": reasons.get(interruption_reason),
                },
            )


class TitleInDatabase(Orderable, CommonControlField):
    journal = ParentalKey(
        Journal, on_delete=models.SET_NULL, related_name="title_in_database", null=True
    )
    indexed_at = models.ForeignKey(
        IndexedAt,
        on_delete=models.SET_NULL,
        verbose_name=_("Indexed At"),
        blank=True,
        null=True,
    )
    title = models.TextField(
        verbose_name=_("Title"),
        null=True,
        blank=True,
    )
    identifier = models.CharField(
        max_length=64,
        verbose_name=_("Identifier"),
        null=True,
        blank=True,
    )

    panels = [
        FieldPanel("indexed_at", read_only=True),
        FieldPanel("title", read_only=True),
        FieldPanel("identifier", read_only=True),
    ]

    class Meta:
        verbose_name = _("Title in Database")
        verbose_name_plural = _("Title in databases")
        unique_together = [
            (
                "journal",
                "indexed_at",
            )
        ]

    @classmethod
    def get(
        cls,
        journal,
        indexed_at,
    ):
        if not journal and not indexed_at:
            raise TitleInDatabaseCreationOrUpdateError(
                "TitleInDatabase.get requires journal, indexed_at e title parameter."
            )
        return cls.objects.get(
            journal=journal,
            indexed_at=indexed_at,
        )

    @classmethod
    def create(
        cls,
        user,
        journal,
        indexed_at=None,
        title=None,
        identifier=None,
    ):
        try:
            obj = cls()
            obj.creator = user
            obj.journal = journal
            obj.indexed_at = indexed_at or obj.indexed_at
            obj.title = title or obj.title
            obj.identifier = identifier or obj.identifier
            obj.save()
            return obj
        except IntegrityError:
            return cls.get(
                journal=journal,
                indexed_at=indexed_at,
                title=title,
                identifier=identifier,
            )

    @classmethod
    def create_or_update(
        cls,
        user,
        journal,
        indexed_at,
        title,
        identifier,
    ):
        try:
            obj = cls.get(journal=journal, indexed_at=indexed_at)
            obj.title = title or obj.title
            obj.identifier = identifier or obj.identifier
            obj.updated_by = user
            obj.save()
            return obj
        except cls.DoesNotExist:
            return cls.create(
                user=user,
                journal=journal,
                indexed_at=indexed_at,
                title=title,
                identifier=identifier,
            )

    def __str__(self):
        return f"{self.indexed_at} | {self.title} | {self.identifier}"


class DataRepository(Orderable, CommonControlField):
    journal = ParentalKey(
        Journal,
        on_delete=models.SET_NULL,
        related_name="data_repository_uri",
        null=True,
    )
    uri = models.URLField(
        blank=True,
        null=True,
        help_text=_("Enter the URI of the data repository."),
    )


class JournalOtherTitle(CommonControlField):
    journal = ParentalKey(
        Journal, on_delete=models.SET_NULL, related_name="other_titles", null=True
    )
    title = models.TextField(null=True, blank=True)

    panels = [FieldPanel("title", read_only=True)]

    class Meta:
        unique_together = [("journal", "title")]

    @classmethod
    def get(
        cls,
        title,
        journal,
    ):
        if not title and not journal:
            raise ValueError("JournalTitle.get requires title paramenter")
        return journal.other_titles.get(title=title)

    @classmethod
    def create(
        cls,
        title,
        journal,
        user,
    ):
        try:
            obj = cls(
                title=title,
                journal=journal,
                creator=user,
            )
            obj.save()
            return obj
        except IntegrityError:
            return cls.get(title=title, journal=journal)

    @classmethod
    def create_or_update(
        cls,
        title,
        journal,
        user,
    ):
        try:
            return cls.get(title=title, journal=journal)
        except cls.DoesNotExist:
            return cls.create(title=title, journal=journal, user=user)

    def __str__(self):
        return f"{self.title}"


class JournalLicense(CommonControlField):
    license_type = models.CharField(max_length=16, null=True, blank=True)

    autocomplete_search_field = "license_type"

    def autocomplete_label(self):
        return str(self)

    panels = [
        FieldPanel("license_type"),
    ]

    class Meta:
        unique_together = [("license_type",)]
        verbose_name = _("License")
        verbose_name_plural = _("Licenses")
        indexes = [
            models.Index(
                fields=[
                    "license_type",
                ]
            ),
        ]

    def __unicode__(self):
        return self.license_type or ""

    def __str__(self):
        return self.license_type or ""

    @classmethod
    def load(cls, user):
        for license_type, v in LICENSE_TYPES:
            cls.create_or_update(user, license_type)

    @classmethod
    def get(
        cls,
        license_type,
    ):
        if not license_type:
            raise ValueError("License.get requires license_type parameters")
        filters = dict(license_type__iexact=license_type)
        try:
            return cls.objects.get(**filters)
        except cls.MultipleObjectsReturned:
            return cls.objects.filter(**filters).first()

    @classmethod
    def create(
        cls,
        user,
        license_type=None,
    ):
        try:
            obj = cls()
            obj.creator = user
            obj.license_type = license_type or obj.license_type
            obj.save()
            return obj
        except IntegrityError:
            return cls.get(license_type=license_type)

    @classmethod
    def create_or_update(
        cls,
        user,
        license_type=None,
    ):
        try:
            return cls.get(license_type=license_type)
        except cls.DoesNotExist:
            return cls.create(user, license_type)


class JournalURL(CommonControlField):
    journal = ParentalKey(
        Journal,
        on_delete=models.SET_NULL,
        related_name="related_journal_urls",
        null=True,
    )
    url = models.URLField(
        null=True,
        blank=True,
        help_text=_(
            "If the journal is published in another site, enter in this field the other site location"
        ),
    )


class EditorialPolicy(Orderable, RichTextWithLanguage, CommonControlField):
    journal = ParentalKey(
        Journal, on_delete=models.SET_NULL, related_name="editorial_policy", null=True
    )


class ArtificialIntelligence(Orderable, RichTextWithLanguage, CommonControlField):
    """
    Artificial Intelligence Policy
    """
    rich_text = RichTextField(
        null=True,
        blank=True,
        help_text=_(
            "Describe the journal's policy on the use of Artificial Intelligence in the preparation, review, and publication of manuscripts."
        ),
    )
    journal = ParentalKey(
        Journal, on_delete=models.SET_NULL, related_name="artificial_intelligence", null=True
    )


class OpenScienceCompliance(Orderable, RichTextWithLanguage, CommonControlField):
    journal = ParentalKey(
        Journal,
        on_delete=models.SET_NULL,
        related_name="open_science_compliance",
        null=True,
    )


class JournalTableOfContents(CharFieldLangMixin, CommonControlField):
    collection = models.ForeignKey(
        Collection,
        verbose_name=_("Collection"),
        on_delete=models.CASCADE,
    )
    journal = models.ForeignKey(
        Journal,
        verbose_name=_("Journal"),
        on_delete=models.CASCADE,
    )
    code = models.CharField(
        max_length=20,
        verbose_name=_("Section code"),
        null=True,
        blank=True,
    )
    panels = [
        AutocompletePanel("journal"),
        AutocompletePanel("collection"),
        FieldPanel("code"),
        AutocompletePanel("language"),
        FieldPanel("text"),
    ]
    base_form_class = CoreAdminModelForm

    class Meta:
        unique_together = [
            ("journal", "collection", "language", "text", "code"),
        ]
        indexes = [
            models.Index(
                fields=[
                    "journal",
                    "collection",
                    "language",
                    "text",
                    "code",
                ]
            ),
        ]

    def __str__(self):
        return f"{self.text} | {self.language} | {self.code}"

    def autocomplete_label(self):
        return str(self)

    @staticmethod
    def autocomplete_custom_queryset_filter(search_term):
        return JournalTableOfContents.objects.filter(
            text__icontains=search_term
        ).distinct()

    @classmethod
    def get(cls, journal, collection, language, text, code):
        if not journal or not language or not text or not collection:
            raise ValueError(
                f"JournalTableOfContents.get requires journal ({journal}), "
                f"language ({language}), text ({text}) and collection ({collection}) parameters"
            )
        language = Language.get(language)
        filters = dict(
            journal=journal,
            language=language,
            text=text,
            collection=collection,
            code=code,
        )
        try:
            return cls.objects.get(**filters)
        except cls.MultipleObjectsReturned:
            return cls.objects.filter(**filters).first()

    @classmethod
    def create(
        cls,
        user,
        journal,
        collection,
        language,
        text,
        code,
    ):
        try:
            language = Language.get(language)
            obj = cls(
                journal=journal,
                collection=collection,
                language=language,
                text=text,
                code=code,
                creator=user,
            )
            obj.save()
            return obj
        except IntegrityError:
            return cls.get(
                journal=journal,
                collection=collection,
                language=language,
                text=text,
                code=code,
            )

    @classmethod
    def create_or_update(
        cls,
        user,
        journal,
        collection,
        language,
        text,
        code=None,
    ):
        try:
            return cls.get(
                journal=journal,
                collection=collection,
                language=language,
                text=text,
                code=code,
            )
        except cls.DoesNotExist:
            return cls.create(
                user=user,
                journal=journal,
                collection=collection,
                language=language,
                text=text,
                code=code,
            )


class JournalTocSection(Orderable, CommonControlField, ClusterableModel):
    # DELETEME ME AFTER MIGRATION TO NEW MODEL JournalTableOfContents
    journal = models.ForeignKey(
        Journal,
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
    )
    panels = [
        AutocompletePanel("journal"),
        InlinePanel("toc_items", label="Table of Contents items"),
    ]

    @staticmethod
    def autocomplete_custom_queryset_filter(search_term):
        return JournalTocSection.objects.filter(
            toc_items__text__icontains=search_term
        ).distinct()

    def autocomplete_label(self):
        return str(self)

    def __str__(self):
        related_values = self.toc_items.all()
        value_list = [
            f"{toc_section.text} ({toc_section.language.code2})"
            for toc_section in related_values
        ]
        return f" | ".join(value_list)


class TocItem(Orderable, TextWithLang, CommonControlField):
    # DELETEME ME AFTER MIGRATION TO NEW MODEL JournalTableOfContents
    journal_toc_section = ParentalKey(
        JournalTocSection,
        on_delete=models.SET_NULL,
        related_name="toc_items",
        null=True,
    )

    def __str__(self):
        return f"{self.text} | {self.language}"


class JournalExporter(BaseExporter):
    """
    Controla exportações de periódicos para o articlemeta
    """

    parent = ParentalKey(
        Journal,
        on_delete=models.CASCADE,
        related_name="exporter",
        verbose_name=_("Journal"),
    )


class AMJournal(BaseLegacyRecord):
    """
    Modelo que representa a coleta de dados de Journal na API Article Meta.

    from:
        https://articlemeta.scielo.org/api/v1/journal/?collection={collection}&issn={issn}"
    """

    pid = models.CharField(
        _("Scielo Issn"),
        max_length=9,
        blank=True,
        null=True,
    )

    # collection e pid são definidos somente pelo sistema (importação do
    # ArticleMeta ou geração automática); campos read_only são excluídos
    # do form, então o usuário não os altera na criação nem na edição.
    panels_legacy_journal = [
        AutocompletePanel("collection", read_only=True),
        FieldPanel("pid", read_only=True),
        FieldPanel("allow_import_from_am"),
        FieldPanel("allow_export_to_am"),
        FieldPanel("status"),
    ]

    panels_articlemeta = [
        FieldPanel("processing_date"),
        FieldPanel("url"),
        FieldPanel("data", read_only=True),
    ]

    edit_handler = TabbedInterface(
        [
            ObjectList(panels_legacy_journal, heading=_("Legacy journal")),
            ObjectList(panels_articlemeta, heading=_("ArticleMeta")),
        ]
    )



class ClassicWebsitePageHTML(models.Model):
    """
    HTML de uma página do periódico no site clássico, por idioma
    (/revistas/{acron}/{prefixo}{page_name}.htm).
    As subclasses informam page_name e a âncora da seção na página nova.
    """

    page_name = None
    anchor = None

    scielo_journal = models.ForeignKey(
        "journal.SciELOJournal",
        on_delete=models.CASCADE,
        related_name="%(class)s",
        verbose_name=_("SciELO Journal"),
    )
    language = models.CharField(
        _("Language"),
        max_length=5,
        choices=choices.CLASSIC_WEBSITE_PAGE_LANGUAGES,
        null=True,
        blank=True,
    )
    source_url = models.URLField(_("Source URL"), max_length=500, null=True, blank=True)
    raw_html = models.TextField(_("Raw HTML"), null=True, blank=True)
    extracted_html = models.TextField(_("Extracted HTML"), null=True, blank=True)
    content_hash = models.CharField(
        _("Content hash"), max_length=64, null=True, blank=True
    )
    status = models.CharField(
        _("Status"),
        max_length=20,
        choices=choices.CLASSIC_WEBSITE_PAGE_FETCH_STATUS,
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
        FieldPanel("extracted_html", read_only=True),
        FieldPanel("raw_html", read_only=True),
    ]

    class Meta:
        abstract = True

    def __str__(self):
        return f"{self.scielo_journal} ({self.language or '-'}) {self.status or ''}".strip()

    @classmethod
    def record(
        cls,
        scielo_journal,
        language,
        source_url,
        http_status=None,
        raw_html=None,
        extracted_html=None,
    ):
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
                status=choices.CLASSIC_WEBSITE_PAGE_FETCH_STATUS_OK,
                raw_html=raw_html,
                extracted_html=extracted_html,
                content_hash=hashlib.sha256(raw_html.encode("utf-8")).hexdigest(),
            )
        elif http_status in (404, 410):
            defaults["status"] = choices.CLASSIC_WEBSITE_PAGE_FETCH_STATUS_NOT_FOUND
        else:
            defaults["status"] = choices.CLASSIC_WEBSITE_PAGE_FETCH_STATUS_ERROR
        obj, _created = cls.objects.update_or_create(
            scielo_journal=scielo_journal,
            language=language,
            defaults=defaults,
        )
        return obj

    @property
    def clean_html(self):
        return self.extracted_html and nh3.clean(self.extracted_html)

    @classmethod
    def get_extracted_html(cls, scielo_journal, language_code):
        """
        HTML extraído da página clássica, sanitizado para ser exibido: o HTML
        vem de fora e pode trazer script, eventos e links javascript:.
        O idioma da página vem primeiro; se ele não tiver conteúdo, segue a
        ordem de CLASSIC_WEBSITE_PAGE_LANGUAGES.
        """
        by_language = dict(
            cls.objects.filter(
                scielo_journal=scielo_journal,
                status=choices.CLASSIC_WEBSITE_PAGE_FETCH_STATUS_OK,
            )
            .exclude(extracted_html__isnull=True)
            .exclude(extracted_html="")
            .values_list("language", "extracted_html")
        )
        languages = [
            (language_code or "")[:2],
            *(code for code, _label in choices.CLASSIC_WEBSITE_PAGE_LANGUAGES),
        ]
        html = next((by_language[code] for code in languages if code in by_language), None)
        return html and nh3.clean(html)


class AuthorInstructionsHTML(ClassicWebsitePageHTML):
    page_name = "instruc"
    anchor = "instructions"

    class Meta:
        verbose_name = _("Author instructions HTML")
        verbose_name_plural = _("Author instructions HTML")
        constraints = [
            models.UniqueConstraint(
                fields=["scielo_journal", "language"],
                name="unique_author_instructions_html_journal_language",
            ),
        ]
        indexes = [
            models.Index(fields=["status"]),
            models.Index(fields=["language"]),
        ]
