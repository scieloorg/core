import django_filters
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.http import HttpResponseRedirect, JsonResponse
from django.urls import path, reverse
from django.utils.functional import cached_property
from django.utils.translation import gettext_lazy as _
from wagtail import hooks
from wagtail.admin.filters import WagtailFilterSet
from wagtail.admin.panels import FieldPanel
from wagtail.admin import widgets as wagtailadmin_widgets
from wagtail.admin.ui.tables import Column
from wagtail.admin.widgets.button import HeaderButton
from wagtail.permissions import policy_registry, register_permission_policy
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
from core.viewsets import (
    ClassicWebsitePageHTMLViewSet,
    CommonControlFieldCreateView,
    CommonControlFieldEditView,
    CommonControlFieldViewSet,
    LegacyRecordSnippetViewSet,
    UserScopedViewSetMixin,
)
from editorialboard.models import EditorialBoardMember
from editorialboard.proxys import JournalProxyEditorialBoard
from journalpage.models import JournalPage

from . import models
from .button_helper import IndexedAtHelper
from .permissions import (
    JournalPermissionPolicy,
    SciELOJournalPermissionPolicy,
    SuperuserPermissionPolicy,
    filter_by_user_journals,
)
from .proxys import (
    JournalProxyAdminOnly,
    JournalProxyEditor,
    JournalProxyPanelInstructionsForAuthors,
    JournalProxyPanelPolicy,
)
from .views import import_file, validate

for model in (
    models.Journal,
    JournalProxyEditor,
    JournalProxyPanelInstructionsForAuthors,
    JournalProxyPanelPolicy,
    JournalProxyEditorialBoard,
):
    register_permission_policy(model, JournalPermissionPolicy(model), exact_class=True)
register_permission_policy(
    JournalProxyAdminOnly,
    SuperuserPermissionPolicy(JournalProxyAdminOnly),
    exact_class=True,
)
register_permission_policy(
    models.SciELOJournal, SciELOJournalPermissionPolicy(models.SciELOJournal)
)
register_permission_policy(
    models.CrossmarkPolicy, JournalPermissionPolicy(models.CrossmarkPolicy, "journal")
)


class OfficialJournalSnippetViewSet(CommonControlFieldViewSet):
    model = models.OfficialJournal
    menu_label = _("Journals (ISSN)")
    inspect_view_enabled = True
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


class JournalExporterSnippetViewSet(CommonControlFieldViewSet):
    model = models.JournalExporter
    inspect_view_enabled = True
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


class JournalEditorFilterSet(JournalFilterSet):
    scielojournal__show_structured_editorial_board = django_filters.BooleanFilter(
        label=_("Website shows the member records"),
    )
    scielojournal__show_structured_author_instructions = django_filters.BooleanFilter(
        label=_("Website shows the instructions by topic"),
    )
    incomplete_editorial_board = django_filters.BooleanFilter(
        method="filter_incomplete_editorial_board",
        label=_("Has incomplete editorial board members"),
    )

    def filter_incomplete_editorial_board(self, queryset, name, value):
        lookup = {
            "pk__in": EditorialBoardMember.objects.incomplete().values("journal")
        }
        return queryset.filter(**lookup) if value else queryset.exclude(**lookup)


class JournalFormsColumn(Column):
    """Um botão para cada formulário do periódico que o usuário pode alterar."""

    cell_template_name = "journal/admin/journal_forms_cell.html"

    def get_cell_context_data(self, instance, parent_context):
        context = super().get_cell_context_data(instance, parent_context)
        context["forms"] = get_journal_forms(
            parent_context["request"].user, instance.pk
        )
        return context


class JournalFormEditView(CommonControlFieldEditView):
    """Edição de um dos formulários do periódico, com atalho para os demais."""

    @cached_property
    def header_buttons(self):
        return [
            HeaderButton(form["label"], url=form["url"], icon_name="edit", priority=i)
            for i, form in enumerate(
                get_journal_forms(self.request.user, self.object.pk)
            )
            if form["model"] is not self.model
        ]


class JournalSnippetViewSet(UserScopedViewSetMixin, SnippetViewSet):
    inspect_view_enabled = True
    menu_icon = "folder"
    add_to_settings_menu = False
    exclude_from_explorer = False
    list_per_page = 20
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
        return (
            super()
            .get_queryset(request)
            .select_related(
                "contact_location__city",
                "contact_location__state",
                "contact_location__country",
                "creator",
                "updated_by",
            )
        )


class JournalAdminSnippetViewSet(JournalSnippetViewSet):
    model = models.Journal
    menu_label = _("Full Record (admin)")
    add_view_class = CommonControlFieldCreateView
    edit_view_class = CommonControlFieldEditView


class JournalAdminEditorSnippetViewSet(JournalSnippetViewSet):
    """Entrada única dos formulários do periódico (JOURNAL_FORMS)."""

    model = JournalProxyEditor
    menu_label = _("Journals")
    edit_view_class = JournalFormEditView
    filterset_class = JournalEditorFilterSet
    list_display = (
        "title",
        JournalFormsColumn("forms", label=_("Forms")),
        "updated",
        "updated_by",
    )


class JournalFormSnippetViewSet(JournalSnippetViewSet):
    """
    Formulário aberto a partir da listagem de JournalAdminEditorSnippetViewSet:
    não tem item de menu e volta para ela depois de salvar.
    """

    edit_view_class = JournalFormEditView
    show_in_group_menu = False

    def get_edit_view_kwargs(self, **kwargs):
        return super().get_edit_view_kwargs(
            index_url_name=JournalProxyEditor.snippet_viewset.get_url_name("list"),
            **kwargs,
        )


class JournalAdminInstructionsForAuthorsSnippetViewSet(JournalFormSnippetViewSet):
    model = JournalProxyPanelInstructionsForAuthors


class JournalAdminPolicySnippetViewSet(JournalFormSnippetViewSet):
    model = JournalProxyPanelPolicy


class JournalAdminEditorialBoardSnippetViewSet(JournalFormSnippetViewSet):
    model = JournalProxyEditorialBoard


class JournalAdminOnlySnippetViewSet(JournalFormSnippetViewSet):
    """Dados de controle (legado e notas), somente para superusuários."""

    model = JournalProxyAdminOnly


# do que muda com mais frequência para o que muda menos
JOURNAL_FORMS = (
    (JournalProxyEditorialBoard, _("Editorial Board")),
    (JournalProxyPanelInstructionsForAuthors, _("Instructions for Authors")),
    (JournalProxyPanelPolicy, _("Policies")),
    (JournalProxyEditor, _("Journal Profile")),
    (JournalProxyAdminOnly, _("Control Data")),
)


def get_journal_forms(user, journal_pk):
    return [
        {
            "model": model,
            "label": label,
            "url": reverse(
                model.snippet_viewset.get_url_name("edit"), args=[journal_pk]
            ),
        }
        for model, label in JOURNAL_FORMS
        if policy_registry.get_by_type(model).user_has_permission(user, "change")
    ]


class SciELOJournalCreateView(CommonControlFieldCreateView):
    initial = {"status": "?"}


class SciELOJournalAdminViewSet(UserScopedViewSetMixin, CommonControlFieldViewSet):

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
        return super().get_queryset(request).select_related("journal", "collection")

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
        form.fields["journal"].queryset = filter_by_user_journals(
            models.Journal.objects.all(), self.request.user
        )
        return form


class CrossmarkPolicyCreateView(CrossmarkPolicyJournalFilterMixin, CreateView):
    def form_valid(self, form):
        self.object = form.save_all(self.request.user)
        return HttpResponseRedirect(self.get_success_url())


class CrossmarkPolicyEditView(CrossmarkPolicyJournalFilterMixin, EditView):
    def form_valid(self, form):
        self.object = form.save_all(self.request.user)
        return HttpResponseRedirect(self.get_success_url())


class CrossmarkPolicyAdmin(UserScopedViewSetMixin, SnippetViewSet):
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
        return super().get_queryset(request).select_related("journal")


class AuthorInstructionsHTMLAdmin(ClassicWebsitePageHTMLViewSet):
    model = models.AuthorInstructionsHTML
    menu_label = _("Author Instructions HTML")
    list_filter = (
        *ClassicWebsitePageHTMLViewSet.list_filter,
        "scielo_journal__show_structured_author_instructions",
    )


class JournalSnippetViewSetGroup(SnippetViewSetGroup):
    menu_label = _("Journals")
    menu_icon = "folder-open-inverse"
    menu_order = get_menu_order("journal")
    items = (
        JournalAdminEditorSnippetViewSet,
        SciELOJournalAdminViewSet,
        OfficialJournalSnippetViewSet,
        JournalAdminSnippetViewSet,
        JournalTableOfContentsViewSet,
        CrossmarkPolicyAdmin,
        JournalExporterSnippetViewSet,
        AMJournalAdmin,
        AuthorInstructionsHTMLAdmin,
        JournalAdminEditorialBoardSnippetViewSet,
        JournalAdminInstructionsForAuthorsSnippetViewSet,
        JournalAdminPolicySnippetViewSet,
        JournalAdminOnlySnippetViewSet,
    )

    def get_submenu_items(self):
        return [
            viewset.get_menu_item(order=order)
            for order, viewset in enumerate(self.registerables, start=1)
            if getattr(viewset, "show_in_group_menu", True)
        ]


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
            yield wagtailadmin_widgets.Button(
                _(f"Preview about journal"),
                url,
                priority=1,
                icon_name="view",
                attrs={"target": "_blank"},
            )
        except AttributeError:
            pass


@hooks.register("register_permissions")
def register_journal_permissions():
    content_types = ContentType.objects.get_for_models(
        JournalProxyEditor,
        JournalProxyPanelInstructionsForAuthors,
        JournalProxyPanelPolicy,
        JournalProxyEditorialBoard,
        JournalProxyAdminOnly,
        models.CrossmarkPolicy,
        for_concrete_models=False,
    )
    return Permission.objects.filter(content_type__in=content_types.values())
