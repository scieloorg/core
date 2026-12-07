from django.urls import include, path, reverse
from django.utils.translation import gettext_lazy as _
from wagtail import hooks
from wagtail.admin.menu import MenuItem
from wagtail.admin.panels import FieldPanel
from wagtail.snippets.models import register_snippet
from wagtail.snippets.views.snippets import SnippetViewSetGroup
from wagtailautocomplete.edit_handlers import AutocompletePanel

from config.menu import get_menu_order
from doi_manager.models import (
    CrossrefAccount,
    CrossRefConfiguration,
    DOIDeposit,
    DOIDepositor,
    DOIInvoice,
    DOIRegistrationFee,
    JournalDOIPrefix,
)
from doi_manager.bulk_actions import CheckStatusBulkAction, DepositAgainBulkAction
from doi_manager.reports import (
    DOIExpensesReportView,
    DOIRegistrationResultsReportView,
    DOIReportView,
)
from doi_manager.views import (
    CommonControlFieldSnippetViewSet,
    CrossRefConfigurationIndexView,
    CrossRefConfigurationRunDepositView,
    DOIDepositActionView,
    DOIDepositIndexView,
    DOIDepositInspectView,
    DOIDepositRequestView,
    DOIExportIdView,
    UserScopedViewSet,
)


class DOIDepositorViewSet(UserScopedViewSet):
    model = DOIDepositor
    journal_lookup = "prefixes__journal_periods__journal"
    user_lookup = "crossref_accounts__users"
    menu_label = _("DOI depositors")
    icon = "user"
    menu_order = 100
    inspect_view_enabled = True
    list_display = (
        "name",
        "crossref_member_id",
        "depositor_name",
        "registrant",
        "is_active",
        "updated",
    )
    list_filter = ("is_active",)
    search_fields = ("name", "crossref_member_id", "depositor_name", "registrant")


class CrossRefConfigurationViewSet(UserScopedViewSet):
    model = CrossRefConfiguration
    journal_lookup = "journal_periods__journal"
    user_lookup = "crossref_accounts__users"
    menu_label = _("DOI prefixes")
    icon = "tag"
    menu_order = 200
    inspect_view_enabled = True
    index_view_class = CrossRefConfigurationIndexView
    list_display = (
        "prefix",
        "depositor",
        "level",
        "auto_deposit",
        "crossref_server",
        "last_auto_deposit_at",
        "updated",
    )
    list_filter = ("depositor", "auto_deposit", "crossref_server")
    search_fields = ("prefix", "depositor__name")


class JournalDOIPrefixViewSet(UserScopedViewSet):
    model = JournalDOIPrefix
    journal_lookup = "journal"
    menu_label = _("Journal DOI prefixes")
    icon = "date"
    menu_order = 300
    list_display = ("journal", "crossref_configuration", "start_date", "end_date")
    list_filter = ("crossref_configuration",)
    search_fields = ("journal__title", "crossref_configuration__prefix")
    panels = [
        AutocompletePanel("crossref_configuration"),
        AutocompletePanel("journal"),
        FieldPanel("start_date"),
        FieldPanel("end_date"),
    ]


class CrossrefAccountViewSet(UserScopedViewSet):
    model = CrossrefAccount
    journal_lookup = "prefixes__journal_periods__journal"
    user_lookup = "users"
    menu_label = _("Crossref accounts")
    icon = "key"
    menu_order = 400
    list_display = ("login", "depositor", "role", "is_active", "updated")
    list_filter = ("is_active", "depositor")
    search_fields = ("login", "role", "depositor__name")


class DOIDepositViewSet(UserScopedViewSet):
    """
    Depósitos de DOI: listados para os usuários do escopo dos periódicos do
    prefixo; realizar e alterar exige conta Crossref autorizada no prefixo
    (ver DOIDepositForm)
    """

    model = DOIDeposit
    journal_lookup = "crossref_configuration__journal_periods__journal"
    user_lookup = "crossref_configuration__crossref_accounts__users"
    menu_label = _("DOI deposits")
    icon = "upload"
    menu_order = 500
    inspect_view_enabled = True
    index_view_class = DOIDepositIndexView
    inspect_view_class = DOIDepositInspectView
    list_display = (
        "__str__",
        "crossref_configuration",
        "article",
        "depositor",
        "trigger",
        "deposit_date",
        "status",
        "n_items",
        "n_success",
        "n_failure",
    )
    list_filter = ("status", "trigger", "crossref_configuration", "depositor", "deposit_date")
    search_fields = (
        "batch_id",
        "submission_id",
        "items__doi",
        "article__pid_v2",
        "article__pid_v3",
    )


class DOIRegistrationFeeViewSet(CommonControlFieldSnippetViewSet):
    model = DOIRegistrationFee
    menu_label = _("DOI registration fees")
    icon = "table"
    menu_order = 600
    list_display = (
        "record_type",
        "start_date",
        "end_date",
        "current_fee",
        "backfile_fee",
        "currency",
        "current_years",
    )
    list_filter = ("record_type", "currency")


class DOIInvoiceViewSet(UserScopedViewSet):
    """
    Faturas dos responsáveis pelo depósito do escopo do usuário; o rascunho
    é recalculado ao salvar (ver DOIInvoiceForm)
    """

    model = DOIInvoice
    journal_lookup = "depositor__prefixes__journal_periods__journal"
    user_lookup = "depositor__crossref_accounts__users"
    menu_label = _("DOI invoices")
    icon = "doc-full"
    menu_order = 700
    inspect_view_enabled = True
    list_display = (
        "depositor",
        "start_date",
        "end_date",
        "status",
        "total",
        "currency",
        "calculated_at",
    )
    list_filter = ("status", "depositor")
    list_export = list_display


class DOIManagerViewSetGroup(SnippetViewSetGroup):
    menu_label = _("DOI")
    menu_icon = "link"
    menu_order = get_menu_order("doi_manager")
    items = (
        DOIDepositorViewSet,
        CrossRefConfigurationViewSet,
        JournalDOIPrefixViewSet,
        CrossrefAccountViewSet,
        DOIDepositViewSet,
        DOIRegistrationFeeViewSet,
        DOIInvoiceViewSet,
    )


register_snippet(DOIManagerViewSetGroup)


@hooks.register("register_admin_urls")
def register_doi_manager_urls():
    urlpatterns = [
        path("deposit/request/", DOIDepositRequestView.as_view(), name="deposit_request"),
        path(
            "deposit/<int:pk>/<str:action>/",
            DOIDepositActionView.as_view(),
            name="deposit_action",
        ),
        path(
            "prefix/<int:pk>/run-deposit/",
            CrossRefConfigurationRunDepositView.as_view(),
            name="run_deposit",
        ),
    ]
    return [path("doi-manager/", include((urlpatterns, "doi_manager"), namespace="doi_manager"))]


# ==============================================================================
# RELATÓRIOS
# ==============================================================================


class DOIReportMenuItem(MenuItem):
    def is_shown(self, request):
        return DOIReportView.permission_policy.user_has_any_permission(
            request.user, DOIReportView.any_permission_required
        )


@hooks.register("register_admin_urls")
def register_doi_manager_report_urls():
    urlpatterns = [
        path("results/", DOIRegistrationResultsReportView.as_view(), name="results"),
        path(
            "results/results/",
            DOIRegistrationResultsReportView.as_view(results_only=True),
            name="results_results",
        ),
        path("results/export-id/", DOIExportIdView.as_view(), name="export_id"),
        path("expenses/", DOIExpensesReportView.as_view(), name="expenses"),
        path(
            "expenses/results/",
            DOIExpensesReportView.as_view(results_only=True),
            name="expenses_results",
        ),
    ]
    return [
        path(
            "reports/doi/",
            include((urlpatterns, "doi_manager_reports"), namespace="doi_manager_reports"),
        )
    ]


@hooks.register("register_reports_menu_item")
def register_doi_registration_results_menu_item():
    return DOIReportMenuItem(
        _("DOI registration results"),
        reverse("doi_manager_reports:results"),
        name="doi-registration-results",
        icon_name="link",
        order=800,
    )


@hooks.register("register_reports_menu_item")
def register_doi_expenses_menu_item():
    return DOIReportMenuItem(
        _("DOI expenses"),
        reverse("doi_manager_reports:expenses"),
        name="doi-expenses",
        icon_name="table",
        order=810,
    )


hooks.register("register_bulk_action", DepositAgainBulkAction)
hooks.register("register_bulk_action", CheckStatusBulkAction)
