"""
Relatório dos Issue sem chaves legadas (AMIssue): sem nenhum AMIssue
vinculado (sem PID legado) ou sem AMIssue em alguma das coleções do
periódico
"""
import django_filters
from django.contrib.admin.utils import quote
from django.contrib.postgres.aggregates import StringAgg
from django.db.models import Count, F, Q
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from wagtail.admin.filters import WagtailFilterSet
from wagtail.admin.ui.tables import Column, DateColumn, TitleColumn
from wagtail.admin.views.reports import ReportView
from wagtail.permission_policies import ModelPermissionPolicy

from collection.models import Collection
from issue.models import Issue

SITUATION_NONE = "none"
SITUATION_PARTIAL = "partial"
SITUATION_ALL = "all"

SITUATION_CHOICES = [
    (SITUATION_NONE, _("Without any legacy key")),
    (SITUATION_PARTIAL, _("Missing legacy key in some collection")),
    (SITUATION_ALL, _("Without any legacy key or missing in some collection")),
]


class IssuesWithoutLegacyKeysFilterSet(WagtailFilterSet):
    situation = django_filters.ChoiceFilter(
        label=_("Situation"),
        choices=SITUATION_CHOICES,
        method="filter_situation",
        empty_label=None,
    )
    collection = django_filters.ModelChoiceFilter(
        label=_("Collection"),
        queryset=Collection.objects.order_by("acron3"),
        field_name="journal__scielojournal__collection",
        distinct=True,
    )
    year = django_filters.CharFilter(label=_("Year"), lookup_expr="exact")

    class Meta:
        model = Issue
        fields = ["situation", "collection", "year"]

    def __init__(self, data=None, *args, **kwargs):
        # sem situation informada, lista os Issue sem nenhum AMIssue
        if data is not None and not data.get("situation"):
            data = data.copy()
            data["situation"] = SITUATION_NONE
        super().__init__(data, *args, **kwargs)

    def filter_situation(self, queryset, name, value):
        none = Q(n_legacy_collections=0)
        partial = Q(n_legacy_collections__gt=0) & Q(
            n_collections__gt=F("n_legacy_collections")
        )
        if value == SITUATION_PARTIAL:
            return queryset.filter(partial)
        if value == SITUATION_ALL:
            return queryset.filter(none | partial)
        return queryset.filter(none)


def get_issue_edit_url(issue):
    return reverse("wagtailsnippets_issue_issue:edit", args=[quote(issue.pk)])


def split_acronyms(value):
    return [item for item in (value or "").split(", ") if item]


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
        Column("legacy_collections", label=_("Collections with legacy key")),
        Column("missing_collections", label=_("Collections without legacy key")),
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
        "legacy_collections",
        "missing_collections",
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
        "legacy_collections": _("Collections with legacy key"),
        "missing_collections": _("Collections without legacy key"),
        "created": _("Created"),
        "updated": _("Updated"),
    }

    def get_queryset(self):
        # mesmo critério de task_complete_issue_legacy_keys: compara o número
        # de coleções do periódico com o de coleções com AMIssue
        return (
            Issue.objects.select_related("journal")
            .annotate(
                n_collections=Count(
                    "journal__scielojournal__collection", distinct=True
                ),
                n_legacy_collections=Count("legacy_issue__collection", distinct=True),
                journal_collections=StringAgg(
                    "journal__scielojournal__collection__acron3",
                    delimiter=", ",
                    distinct=True,
                    ordering="journal__scielojournal__collection__acron3",
                    default="",
                ),
                legacy_collections=StringAgg(
                    "legacy_issue__collection__acron3",
                    delimiter=", ",
                    distinct=True,
                    ordering="legacy_issue__collection__acron3",
                    default="",
                ),
            )
            .order_by("journal__title", "year", "volume", "number", "supplement")
        )

    def decorate_paginated_queryset(self, object_list):
        for issue in object_list:
            legacy = set(split_acronyms(issue.legacy_collections))
            issue.missing_collections = ", ".join(
                sorted(
                    acron
                    for acron in split_acronyms(issue.journal_collections)
                    if acron not in legacy
                )
            )
        return object_list
