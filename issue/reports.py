"""
Relatório dos Issue sem chaves legadas (sem nenhum AMIssue vinculado, ou
seja, sem PID legado em nenhuma coleção)
"""
import django_filters
from django.contrib.admin.utils import quote
from django.contrib.postgres.aggregates import StringAgg
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from wagtail.admin.filters import WagtailFilterSet
from wagtail.admin.ui.tables import Column, DateColumn, TitleColumn
from wagtail.admin.views.reports import ReportView
from wagtail.permission_policies import ModelPermissionPolicy

from collection.models import Collection
from issue.models import Issue


class IssuesWithoutLegacyKeysFilterSet(WagtailFilterSet):
    collection = django_filters.ModelChoiceFilter(
        label=_("Collection"),
        queryset=Collection.objects.order_by("acron3"),
        field_name="journal__scielojournal__collection",
        distinct=True,
    )
    year = django_filters.CharFilter(label=_("Year"), lookup_expr="exact")

    class Meta:
        model = Issue
        fields = ["collection", "year"]


def get_issue_edit_url(issue):
    return reverse("wagtailsnippets_issue_issue:edit", args=[quote(issue.pk)])


class IssuesWithoutLegacyKeysReportView(ReportView):
    page_title = _("Issues without legacy keys")
    header_icon = "warning"
    filterset_class = IssuesWithoutLegacyKeysFilterSet
    index_url_name = "issue_reports:issues_without_legacy_keys"
    index_results_url_name = "issue_reports:issues_without_legacy_keys_results"
    permission_policy = ModelPermissionPolicy(Issue)
    any_permission_required = ["add", "change"]

    columns = [
        TitleColumn(
            "issue",
            label=_("Issue"),
            accessor=str,
            get_url=get_issue_edit_url,
        ),
        Column("journal", label=_("Journal")),
        Column("year", label=_("Year")),
        Column("volume", label=_("Volume")),
        Column("number", label=_("Number")),
        Column("supplement", label=_("Supplement")),
        Column("journal_collections", label=_("Journal collections")),
        DateColumn("created", label=_("Created")),
        DateColumn("updated", label=_("Updated")),
    ]

    list_export = [
        "id",
        "journal",
        "year",
        "volume",
        "number",
        "supplement",
        "issue_pid_suffix",
        "journal_collections",
        "created",
        "updated",
    ]
    export_headings = {
        "id": "ID",
        "journal": _("Journal"),
        "year": _("Year"),
        "volume": _("Volume"),
        "number": _("Number"),
        "supplement": _("Supplement"),
        "issue_pid_suffix": _("Issue PID suffix"),
        "journal_collections": _("Journal collections"),
        "created": _("Created"),
        "updated": _("Updated"),
    }

    def get_queryset(self):
        return (
            Issue.objects.filter(legacy_issue__isnull=True)
            .select_related("journal")
            .annotate(
                journal_collections=StringAgg(
                    "journal__scielojournal__collection__acron3",
                    delimiter=", ",
                    distinct=True,
                    default="",
                )
            )
            .order_by("journal__title", "year", "volume", "number", "supplement")
        )
