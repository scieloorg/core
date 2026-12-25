import sys

from django.contrib import messages
from django.urls import include, path, reverse
from django.utils.translation import gettext_lazy as _
from wagtail import hooks
from wagtail.admin.menu import MenuItem
from wagtail.snippets.models import register_snippet
from wagtail.snippets.views.snippets import (
    SnippetViewSet,
    SnippetViewSetGroup,
)

from collection.filters import CollectionFilterViewSetMixin
from config.menu import get_menu_order
from core.viewsets import (
    CommonControlFieldCreateView,
    CommonControlFieldEditView,
    CommonControlFieldViewSet,
    LegacyRecordSnippetViewSet,
)
from issue.models import Issue, IssueExporter, AMIssue
from issue.reports import IssuesWithoutLegacyKeysReportView
from tracker.models import UnexpectedEvent


class AMIssueAdminViewSet(CollectionFilterViewSetMixin, LegacyRecordSnippetViewSet):

    model = AMIssue
    inspect_view_enabled = True
    menu_label = _("ArticleMeta Issue")
    # add_view_class = AMIssueCreateView
    menu_icon = "folder"
    menu_order = 200
    add_to_settings_menu = False
    exclude_from_explorer = False

    list_display = (
        "pid",
        "collection",
        "new_record",
        "status",
        "allow_import_from_am",
        "allow_export_to_am",
        "processing_date",
        "updated",
    )
    list_filter = (
        "status",
        "allow_import_from_am",
        "allow_export_to_am",
        "collection",
        "new_record__year",
    )
    search_fields = (
        "pid",
        "processing_date",
        "new_record__journal__title",
        "new_record__journal__scielojournal__journal_acron",
        "new_record__year",
        "new_record__volume",
    )
    # Deve ficar disponível somente para ADM


def register_issue_legacy_keys(request, issue):
    """
    Issue criado ou editado no core (formulário): cria as chaves legadas
    (AMIssue) que faltam e marca todos os seus AMIssue como mantidos no core
    (importação do ArticleMeta bloqueada, exportação liberada).

    Falhas são registradas em UnexpectedEvent e exibidas como aviso, sem
    impedir a gravação do Issue.
    """
    try:
        issue.create_legacy_keys(request.user)
    except Exception as e:
        exc_type, exc_value, exc_traceback = sys.exc_info()
        UnexpectedEvent.create(
            exception=e,
            exc_traceback=exc_traceback,
            detail={
                "operation": "register_issue_legacy_keys",
                "issue": str(issue),
            },
        )
        messages.warning(
            request,
            _("Issue saved, but it could not be associated with its collections: %s") % e,
        )
    issue.mark_legacy_keys_as_managed_in_core(request.user)


class IssueCreateView(CommonControlFieldCreateView):
    def form_valid(self, form):
        response = super().form_valid(form)
        register_issue_legacy_keys(self.request, self.object)
        return response


class IssueEditView(CommonControlFieldEditView):
    def form_valid(self, form):
        response = super().form_valid(form)
        # salvar sem alteração não transfere o Issue para o core
        if getattr(self, "has_content_changes", True):
            register_issue_legacy_keys(self.request, self.object)
        return response


class IssueAdminSnippetViewSet(CollectionFilterViewSetMixin, SnippetViewSet):
    model = Issue
    inspect_view_enabled = True
    menu_label = _("Issues")
    add_view_class = IssueCreateView
    edit_view_class = IssueEditView
    menu_icon = "folder-open-inverse"
    menu_order = 150
    add_to_settings_menu = False
    exclude_from_explorer = False

    def get_edit_handler_for_update(self):
        """
        Edit handler usado apenas no IssueEditView (definido no modelo em
        Issue.edit_handler_for_update).
        """
        return self.model.edit_handler_for_update.bind_to_model(self.model)

    def get_edit_view_kwargs(self, **kwargs):
        edit_handler = self.get_edit_handler_for_update()
        return super().get_edit_view_kwargs(
            panel=edit_handler,
            form_class=edit_handler.get_form_class(),
            **kwargs,
        )

    list_display = (
        "short_identification",
        "journal",
        "year",
        "issue_folder",
        "total_articles",
        "updated",
        "updated_by",
        "created",
        "creator",
    )
    list_filter = (
        "journal__scielojournal__collection",
        "year",
    )
    search_fields = (
        "journal__title",
        "journal__official__issn_print",
        "journal__official__issn_electronic",
        "issue_folder",
        "year",
    )

    def get_queryset(self, request):
        # Base queryset com otimizações
        qs = Issue.objects.select_related(
            "journal",
            "creator",
            "updated_by",
        )
        
        user = request.user
        
        # Verificação de autenticação
        if not user.is_authenticated:
            return qs.none()

        if user.is_superuser:
            return qs.all()

        # Usar as novas properties do modelo User
        if user.has_collection_permission and user.collection_ids:
            return qs.filter(
                journal__scielojournal__collection__id__in=user.collection_ids
            ).distinct()
            
        if user.has_journal_permission and user.journal_ids:
            return qs.filter(
                journal__id__in=user.journal_ids
            ).distinct()
        
        return qs.none()


class IssueExporterAdmin(CollectionFilterViewSetMixin, CommonControlFieldViewSet):
    model = IssueExporter
    inspect_view_enabled = True
    menu_label = _("Issue Exports")
    menu_icon = "folder-open-inverse"
    menu_order = 160
    add_to_settings_menu = False
    exclude_from_explorer = False

    list_display = (
        "parent",
        "status",
        "collection",
        "destination",
        "updated",
    )
    list_filter = (
        "collection",
        "status",
        "destination",
    )
    search_fields = (
        "issue__journal__title",
        "issue__number",
        "issue__volume",
        "issue__year",
    )


class IssueAdminSnippetViewSetGroup(SnippetViewSetGroup):
    menu_label = _("Issues")
    menu_icon = "folder-open-inverse"
    menu_order = get_menu_order("issue")
    items = (
        IssueAdminSnippetViewSet,
        AMIssueAdminViewSet,
        IssueExporterAdmin,
    )


register_snippet(IssueAdminSnippetViewSetGroup)


# ==============================================================================
# RELATÓRIOS
# ==============================================================================

class IssueReportMenuItem(MenuItem):
    def is_shown(self, request):
        return IssuesWithoutLegacyKeysReportView.permission_policy.user_has_any_permission(
            request.user, IssuesWithoutLegacyKeysReportView.any_permission_required
        )


@hooks.register("register_admin_urls")
def register_issue_report_urls():
    urlpatterns = [
        path(
            "issues-without-legacy-keys/",
            IssuesWithoutLegacyKeysReportView.as_view(),
            name="issues_without_legacy_keys",
        ),
        path(
            "issues-without-legacy-keys/results/",
            IssuesWithoutLegacyKeysReportView.as_view(results_only=True),
            name="issues_without_legacy_keys_results",
        ),
    ]
    return [
        path(
            "reports/issue/",
            include((urlpatterns, "issue_reports"), namespace="issue_reports"),
        )
    ]


@hooks.register("register_reports_menu_item")
def register_issues_without_legacy_keys_menu_item():
    return IssueReportMenuItem(
        _("Issues without legacy keys"),
        reverse("issue_reports:issues_without_legacy_keys"),
        name="issues-without-legacy-keys",
        icon_name="warning",
        order=1100,
    )
