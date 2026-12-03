import django_filters
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.db.models import Prefetch
from django.http import HttpResponseRedirect, JsonResponse
from django.urls import path
from django.utils.translation import gettext_lazy as _
from wagtail import hooks
from wagtail.admin.filters import WagtailFilterSet
from wagtail.admin.panels import FieldPanel
from wagtail.snippets import widgets as wagtailsnippets_widgets
from wagtail.snippets.models import register_snippet
from wagtail.snippets.views.snippets import (
    CreateView,
    EditView,
    SnippetViewSet,
    SnippetViewSetGroup,
)
from wagtailautocomplete.edit_handlers import AutocompletePanel

from collection.models import Collection
from config.menu import get_menu_order
from core.viewsets import LegacyRecordSnippetViewSet
from journalpage.models import JournalPage

from . import models
from .button_helper import IndexedAtHelper
from .proxys import (
    JournalProxyAdminOnly,
    JournalProxyEditor,
    JournalProxyPanelInstructionsForAuthors,
    JournalProxyPanelPolicy,
)
from .views import import_file, validate


class OfficialJournalCreateViewSnippet(CreateView):
    def form_valid(self, form):
        self.object = form.save_all(self.request.user)
        return HttpResponseRedirect(self.get_success_url())


class OfficialJournalSnippetViewSet(SnippetViewSet):
    model = models.OfficialJournal
    menu_label = _("Journals (ISSN)")
    inspect_view_enabled = True
    add_view_class = OfficialJournalCreateViewSnippet
    menu_icon = "folder"
    menu_order = 100
    add_to_settings_menu = False
    exclude_from_explorer = False
    list_display = (
        "title",
        "initial_year",
        "issn_print",
        "issn_print_is_active",
        "issn_electronic",
        "updated",
    )
    list_filter = (
        "issn_print_is_active",
        "terminate_year",
        "country",
    )
    search_fields = (
        "title",
        "issn_print",
        "issn_electronic",
        "issnl",
    )


class JournalExporterCreateView(CreateView):
    def form_valid(self, form):
        self.object = form.save_all(self.request.user)
        return HttpResponseRedirect(self.get_success_url())


class JournalExporterSnippetViewSet(SnippetViewSet):
    model = models.JournalExporter
    inspect_view_enabled = True
    add_view_class = JournalExporterCreateView
    menu_label = _("Journal Exporter")
    menu_icon = "folder"
    menu_order = 300
    add_to_settings_menu = False
    exclude_from_explorer = False

    list_display = (
        "parent",
        "pid",
        "status",
        "collection",
        "destination",
        "updated",
    )
    list_filter = (
        "collection",
        "destination",
        "status",
    )
    search_fields = (
        "parent__title",
        "pid",
    )


class JournalFormValidMixin:
    """Mixin for handling form_valid in Journal views"""

    def form_valid(self, form):
        self.object = form.save_all(self.request.user)
        return HttpResponseRedirect(self.get_success_url())


class JournalCreateView(JournalFormValidMixin, CreateView):
    pass


class JournalEditView(JournalFormValidMixin, EditView):
    """
    Custom EditView for Journal that uses JournalFormValidMixin to handle form_valid.
    The mixin ensures proper form handling by calling form.save_all(request.user).
    """
    pass


class JournalFilterSet(WagtailFilterSet):
    # SciELOJournal.journal has no related_name, so django-filter labels this
    # reverse lookup "[invalid name]". Set the label explicitly.
    scielojournal__collection = django_filters.ModelChoiceFilter(
        queryset=Collection.objects.all(),
        label=_("Collection"),
    )

    class Meta:
        model = models.Journal
        fields = [
            "journal_use_license",
            "publishing_model",
            "subject",
            "scielojournal__collection",
            "official__country",
        ]


class FilteredJournalQuerysetMixin:
    """
    Mixin que filtra o queryset de journals baseado nas permissões
    e grupos do usuário (COLLECTION_TEAM ou JOURNAL_TEAM).
    """

    list_display = (
        "title",
        "contact_location",
        "created",
        "updated",
        "creator",
        "updated_by",
    )
    filterset_class = JournalFilterSet
    search_fields = (
        "title",
        "official__issn_print",
        "official__issn_electronic",
        "contact_location__country__name",
    )

    def get_queryset(self, request):
        qs = (
            models.Journal.objects
            # ForeignKey relationships - use select_related for forward ForeignKey lookups
            .select_related(
                "official",
                "contact_location",
                "contact_location__country",
                "main_collection",
                "standard",
                "vocabulary",
                "journal_use_license",
                "use_license",
                "logo",
                "creator",
                "updated_by",
            )
            # Many-to-Many and reverse ForeignKey relationships - use prefetch_related
            .prefetch_related(
                # M2M fields
                "indexed_at",
                "additional_indexed_at",
                "subject",
                "subject_descriptor",
                "wos_db",
                "wos_area",
                "text_language",
                "abstract_language",
                "format_check_list",
                "digital_pa",
                # Inline panels with nested selects for better performance
                Prefetch(
                    "owner_history",
                    queryset=models.OwnerHistory.objects.select_related(
                        "institution", "organization", "organization__location"
                    ),
                ),
                Prefetch(
                    "publisher_history",
                    queryset=models.PublisherHistory.objects.select_related(
                        "institution", "organization", "organization__location"
                    ),
                ),
                Prefetch(
                    "sponsor_history",
                    queryset=models.SponsorHistory.objects.select_related(
                        "institution", "organization", "organization__location"
                    ),
                ),
                Prefetch(
                    "copyright_holder_history",
                    queryset=models.CopyrightHolderHistory.objects.select_related(
                        "institution", "organization", "organization__location"
                    ),
                ),
                # Other inline panels (reverse ForeignKeys via ParentalKey)
                "other_titles",
                "thematic_area",
                "thematic_area__thematic_area",
                "mission",
                "history",
                "focus",
                "journal_email",
                "related_journal_urls",
                "title_in_database",
                "social_networks",
                "open_science_form_files",
                "open_data",
                "preprint",
                "peer_review",
                "open_science_compliance",
                "ethics",
                "ethics_committee",
                "copyright",
                "website_responsibility",
                "author_responsibility",
                "policies",
                "digital_preservation",
                "conflict_policy",
                "software_adoption",
                "gender_issues",
                "fee_charging",
                "editorial_policy",
                "accepted_document_types",
                "authors_contributions",
                "preparing_manuscript",
                "digital_assets",
                "citations_and_references",
                "supp_docs_submission",
                "financing_statement",
                "acknowledgements",
                "additional_information",
                "notes",
                "scielojournal_set",
                "scielojournal_set__collection",
            )
        )
        user = request.user
        if not user.is_authenticated:
            return qs.none()

        if user.is_superuser:
            return qs.all()

        if user.has_collection_permission and user.collection_ids:
            return qs.filter(
                scielojournal__collection__in=user.collection_ids
            ).distinct()
        elif user.has_journal_permission and user.journal_ids:
            return qs.filter(scielojournal__journal__id__in=user.journal_ids).distinct()
        return qs.none()


class JournalAdminSnippetViewSet(FilteredJournalQuerysetMixin, SnippetViewSet):
    model = models.Journal
    inspect_view_enabled = True
    menu_label = _("Journals (admin)")
    add_view_class = JournalCreateView
    edit_view_class = JournalEditView
    menu_icon = "folder"
    menu_order = get_menu_order("journal")
    add_to_settings_menu = False
    exclude_from_explorer = False
    list_per_page = 20


class JournalAdminEditorSnippetViewSet(FilteredJournalQuerysetMixin, SnippetViewSet):
    model = JournalProxyEditor
    inspect_view_enabled = True
    menu_label = _("Journals")
    edit_view_class = JournalEditView
    menu_icon = "folder"
    menu_order = get_menu_order("journal")
    add_to_settings_menu = False
    exclude_from_explorer = False
    list_per_page = 20


class JournalAdminPolicySnippetViewSet(FilteredJournalQuerysetMixin, SnippetViewSet):
    model = JournalProxyPanelPolicy
    inspect_view_enabled = True
    menu_label = _("Journal Policies")
    edit_view_class = JournalEditView
    menu_icon = "folder"
    menu_order = get_menu_order("journal")
    add_to_settings_menu = False
    exclude_from_explorer = False
    list_per_page = 20


class JournalAdminInstructionsForAuthorsSnippetViewSet(
    FilteredJournalQuerysetMixin, SnippetViewSet
):
    model = JournalProxyPanelInstructionsForAuthors
    inspect_view_enabled = True
    menu_label = _("Journal Instructions for Authors")
    edit_view_class = JournalEditView
    menu_icon = "folder"
    menu_order = get_menu_order("journal")
    add_to_settings_menu = False
    exclude_from_explorer = False
    list_per_page = 20


class JournalAdminOnlySnippetViewSet(FilteredJournalQuerysetMixin, SnippetViewSet):
    """
    ViewSet for admin-only journal tabs (Legacy Compatibility and Notes).
    Only accessible to superusers.
    """
    model = JournalProxyAdminOnly
    inspect_view_enabled = True
    menu_label = _("Journals (Admin Only)")
    edit_view_class = JournalEditView
    menu_icon = "folder"
    menu_order = get_menu_order("journal")
    add_to_settings_menu = False
    exclude_from_explorer = False
    list_per_page = 20

    def get_queryset(self, request):
        # Only allow superusers to access this viewset
        user = request.user
        if not user.is_authenticated or not user.is_superuser:
            return models.Journal.objects.none()

        # For superusers, return all journals with optimizations
        return super().get_queryset(request)


class SciELOJournalCreateView(CreateView):
    initial = {"status": "?"}

    def form_valid(self, form):
        self.object = form.save_all(self.request.user)
        return HttpResponseRedirect(self.get_success_url())


class SciELOJournalAdminViewSet(SnippetViewSet):

    model = models.SciELOJournal
    inspect_view_enabled = True
    menu_label = _("SciELO Journals")
    add_view_class = SciELOJournalCreateView
    menu_icon = "folder"
    menu_order = 200
    add_to_settings_menu = False
    exclude_from_explorer = False

    list_display = (
        "journal__title",
        "journal__official__initial_year",
        "issn_scielo",
        "journal_acron",
        "collection",
        "status",
        "created",
        "updated",
    )
    list_filter = (
        "status",
        "collection",
    )
    search_fields = (
        "journal_acron",
        "journal__title",
        "issn_scielo",
    )

    def get_queryset(self, request):
        user = request.user
        if user.is_superuser:
            return models.SciELOJournal.objects.select_related("journal", "collection")

        if user.journal_ids:
            return models.SciELOJournal.objects.filter(
                journal__in=user.journal_ids
            ).select_related("journal", "collection")

        if user.collection_ids:
            return models.SciELOJournal.objects.filter(
                collection__in=user.collection_ids
            ).select_related("journal", "collection")

        return models.SciELOJournal.objects.none()

    def get_urlpatterns(self):
        return super().get_urlpatterns() + [
            path("form-helper/", self.form_helper_view, name="form_helper"),
        ]

    def form_helper_view(self, request):
        """
        Usado pelo JS do formulário: ISSN SciELO e acrônimo sugerido para o
        periódico, e se o acrônimo já existe na coleção.
        """
        pk = lambda key: request.GET.get(key, "").isdigit() and request.GET[key] or None
        journal = models.Journal.objects.filter(pk=pk("journal")).first()
        suggested = models.SciELOJournal.suggest_journal_acron(journal)
        acron = request.GET.get("acron") or suggested
        exists = bool(
            pk("collection")
            and acron
            and models.SciELOJournal.objects.filter(
                collection_id=pk("collection"), journal_acron=acron
            )
            .exclude(pk=pk("exclude"))
            .exists()
        )
        return JsonResponse(
            {
                "issn_scielo": models.SciELOJournal.get_issn_scielo_from_journal(journal),
                "suggested_acron": suggested,
                "message": _("Acronym {} is already used in this collection.").format(acron)
                if exists
                else "",
            }
        )


class AMJournalAdmin(LegacyRecordSnippetViewSet):
    model = models.AMJournal
    menu_label = _("AM Journal")
    menu_icon = "folder"
    menu_order = get_menu_order("amjournal")
    list_display = ("pid", "collection", "processing_date", "status", "allow_import_from_am", "allow_export_to_am", "updated")
    list_filter = ("collection", "status", "allow_import_from_am", "allow_export_to_am")
    search_fields = ("pid",)


class JournalTableOfContentsViewSet(SnippetViewSet):
    model = models.JournalTableOfContents
    menu_label = _("Journal Table of Contents")
    menu_icon = "list-ul"
    menu_order = 300
    add_to_settings_menu = False

    list_display = (
        "journal",
        "collection",
        "text",
        "language",
        "code",
        "created",
        "updated",
    )
    list_filter = (
        "collection",
        "language",
        "code",
        "created",
        "updated",
    )
    search_fields = (
        "text",
        "code",
        "journal__title",
        "collection__main_name",
        "collection__acron3",
    )
    list_per_page = 20
    ordering = ("journal__title", "text", "code", "collection__main_name")


class CrossmarkPolicyJournalFilterMixin:
    """Restricts the journal field queryset based on user permissions to prevent
    users from creating/editing policies for journals outside their scope."""

    def get_form(self, form_class=None):
        form = super().get_form(form_class)
        user = self.request.user
        if not user.is_superuser:
            if user.has_collection_permission and user.collection_ids:
                form.fields["journal"].queryset = models.Journal.objects.filter(
                    scielojournal__collection__in=user.collection_ids
                ).distinct()
            elif user.has_journal_permission and user.journal_ids:
                form.fields["journal"].queryset = models.Journal.objects.filter(
                    id__in=user.journal_ids
                ).distinct()
            else:
                form.fields["journal"].queryset = models.Journal.objects.none()
        return form


class CrossmarkPolicyCreateView(CrossmarkPolicyJournalFilterMixin, CreateView):
    def form_valid(self, form):
        self.object = form.save_all(self.request.user)
        return HttpResponseRedirect(self.get_success_url())


class CrossmarkPolicyEditView(CrossmarkPolicyJournalFilterMixin, EditView):
    def form_valid(self, form):
        self.object = form.save_all(self.request.user)
        return HttpResponseRedirect(self.get_success_url())


class CrossmarkPolicyAdmin(SnippetViewSet):
    model = models.CrossmarkPolicy
    menu_label = _("Crossmark Policies")
    add_view_class = CrossmarkPolicyCreateView
    edit_view_class = CrossmarkPolicyEditView
    inspect_view_enabled = True
    menu_icon = "folder"
    menu_order = get_menu_order("journal")
    add_to_settings_menu = False
    exclude_from_explorer = False
    list_per_page = 20

    panels = [
        AutocompletePanel("journal"),
        FieldPanel("doi"),
        FieldPanel("is_active"),
        AutocompletePanel("language"),
        FieldPanel("rich_text"),
        FieldPanel("url"),
    ]

    list_display = (
        "journal",
        "doi",
        "is_active",
        "url",
        "created",
        "updated",
    )
    list_filter = ("is_active",)
    search_fields = (
        "doi",
        "url",
        "journal__title",
    )

    def get_queryset(self, request):
        qs = models.CrossmarkPolicy.objects.select_related(
            "journal",
        )
        user = request.user
        if not user.is_authenticated:
            return qs.none()

        if user.is_superuser:
            return qs.all()

        if user.has_collection_permission and user.collection_ids:
            return qs.filter(
                journal__scielojournal__collection__in=user.collection_ids
            ).distinct()
        elif user.has_journal_permission and user.journal_ids:
            return qs.filter(
                journal__id__in=user.journal_ids
            ).distinct()
        return qs.none()


class JournalSnippetViewSetGroup(SnippetViewSetGroup):
    menu_label = _("Journals")
    menu_icon = "folder-open-inverse"
    menu_order = get_menu_order("journal")
    items = (
        OfficialJournalSnippetViewSet,
        JournalAdminSnippetViewSet,
        SciELOJournalAdminViewSet,
        JournalAdminEditorSnippetViewSet,
        JournalExporterSnippetViewSet,
        JournalAdminPolicySnippetViewSet,
        JournalAdminInstructionsForAuthorsSnippetViewSet,
        JournalAdminOnlySnippetViewSet,
        JournalTableOfContentsViewSet,
        CrossmarkPolicyAdmin,
        AMJournalAdmin,
    )


register_snippet(JournalSnippetViewSetGroup)


class IndexedAtAdmin(SnippetViewSet):
    model = models.IndexedAt
    menu_label = _("Indexed At")
    menu_icon = "folder"
    menu_order = 100
    add_to_settings_menu = False
    list_display = ("name", "acronym", "url", "description", "type", "updated")
    list_filter = ("type",)
    search_fields = ("name", "acronym")
    list_export = ("name", "acronym", "url", "description", "type")
    export_filename = "indexed_at"


class AdditionalIndexedAtAdmin(SnippetViewSet):
    model = models.AdditionalIndexedAt
    menu_label = _("Additional Indexed At")
    menu_icon = "folder"
    menu_order = 110
    add_to_settings_menu = False
    list_display = ("name", "updated")
    search_fields = ("name",)


class IndexedAtFileAdmin(SnippetViewSet):
    model = models.IndexedAtFile
    button_helper_class = IndexedAtHelper
    menu_label = _("Indexed At Upload")
    menu_icon = "folder"
    menu_order = 200
    add_to_settings_menu = False
    list_display = ("attachment", "line_count", "is_valid")
    list_filter = ("is_valid",)
    search_fields = ("attachment",)


class WebOfKnowledgeAdmin(SnippetViewSet):
    model = models.WebOfKnowledge
    menu_icon = "folder"
    menu_order = 100
    add_to_settings_menu = False
    list_display = (
        "code",
        "value",
        "updated",
    )

    search_fields = (
        "code",
        "value",
    )


class SubjectAdmin(SnippetViewSet):
    model = models.Subject
    menu_icon = "folder"
    menu_order = 300
    add_to_settings_menu = False
    list_display = (
        "code",
        "value",
        "updated",
    )

    search_fields = (
        "code",
        "value",
    )


class WosAreaAdmin(SnippetViewSet):
    model = models.WebOfKnowledgeSubjectCategory
    menu_icon = "folder"
    menu_order = 400
    add_to_settings_menu = False
    list_display = ("value", "updated")
    search_fields = ("value",)


class StandardAdmin(SnippetViewSet):
    model = models.Standard
    menu_icon = "folder"
    menu_order = 500
    add_to_settings_menu = False
    list_display = (
        "code",
        "value",
        "updated",
    )

    search_fields = (
        "code",
        "value",
    )


class ArticleSubmissionFormatCheckListAdmin(SnippetViewSet):
    model = models.ArticleSubmissionFormatCheckList
    menu_label = _("Article Submission Format Check List")
    menu_icon = "folder"
    menu_order = get_menu_order("article_subm")


# modeladmin_register(ArticleSubmissionFormatCheckListAdmin)


@hooks.register("register_admin_urls")
def register_calendar_url():
    return [
        path(
            "controlled_lists/indexedatfile/validate",
            validate,
            name="validate",
        ),
        path(
            "controlled_lists/indexedatfile/import_file",
            import_file,
            name="import_file",
        ),
    ]


@hooks.register("register_snippet_listing_buttons")
def snippet_listing_buttons(snippet, user, next_url=None):
    if isinstance(snippet, models.Journal):
        journal_page = JournalPage.objects.filter(slug="journal").first()
        scielo_journal = (
            models.SciELOJournal.objects.only("collection__acron3", "journal_acron")
            .select_related("collection")
            .filter(journal=snippet)
            .first()
        )
        try:
            url = journal_page.get_url() + journal_page.reverse_subpage(
                "bibliographic",
                args=[scielo_journal.collection.acron3, scielo_journal.journal_acron],
            )
            yield wagtailsnippets_widgets.SnippetListingButton(
                _(f"Preview about journal"),
                url,
                priority=1,
                icon_name="view",
                attrs={"target": "_blank"},
            )
        except AttributeError:
            pass


@hooks.register("register_permissions")
def register_ctf_permissions():
    model = JournalProxyEditor
    content_type = ContentType.objects.get_for_model(model, for_concrete_model=False)
    return Permission.objects.filter(content_type=content_type)


@hooks.register("register_permissions")
def register_ctf_permissions_1():
    model = JournalProxyPanelPolicy
    content_type = ContentType.objects.get_for_model(model, for_concrete_model=False)
    return Permission.objects.filter(content_type=content_type)


@hooks.register("register_permissions")
def register_ctf_permissions_2():
    model = JournalProxyPanelInstructionsForAuthors
    content_type = ContentType.objects.get_for_model(model, for_concrete_model=False)
    return Permission.objects.filter(content_type=content_type)


@hooks.register("register_permissions")
def register_journal_admin_only_permissions():
    model = JournalProxyAdminOnly
    content_type = ContentType.objects.get_for_model(model, for_concrete_model=False)
    return Permission.objects.filter(content_type=content_type)


@hooks.register("register_permissions")
def register_crossmark_policy_permissions():
    content_type = ContentType.objects.get_for_model(models.CrossmarkPolicy)
    return Permission.objects.filter(content_type=content_type)
