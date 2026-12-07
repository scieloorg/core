"""
Resultados do depósito de DOI (equivalente às páginas do doi_request):

- DOIRegistrationResultsReportView: resultado de cada DOI depositado (página
  de depósitos do doi_request), com busca por DOI / PID e filtros por
  situação, prefixo, responsável, periódico (título, acrônimo ou ISSN),
  coleção, ano de publicação e data do depósito
- DOIExpensesReportView: custos por mês e responsável pelo depósito
  (páginas de despesas do doi_request), com registros novos recentes e
  antigos e atualizações, pela taxa vigente na data do depósito
- export_id_lines: lista de DOIs e PIDs no formato ID do ISIS, com os DOIs
  das referências resolvidos pela Crossref (export2id do doi_request)

Os registros são restritos ao escopo do usuário (ver
doi_manager.permissions.filter_by_user).
"""
from decimal import Decimal

import django_filters
from django.contrib.admin.utils import quote
from django.db.models import F, Q
from django.db.models.functions import Lower
from django.urls import reverse
from django.utils import timezone
from django.utils.functional import cached_property
from django.utils.translation import gettext_lazy as _
from wagtail.admin.filters import DateRangePickerWidget, WagtailFilterSet
from wagtail.admin.ui.tables import Column, DateColumn, TitleColumn
from wagtail.admin.views.reports import ReportView
from wagtail.admin.widgets.button import HeaderButton
from wagtail.permission_policies import ModelPermissionPolicy

from collection.models import Collection
from doi_manager import choices
from doi_manager.models import (
    CrossRefConfiguration,
    DOIDeposit,
    DOIDepositItem,
    DOIDepositor,
    DOIInvoice,
    DOIRegistrationFee,
)
from doi_manager.permissions import filter_by_user

ITEM_JOURNAL_LOOKUP = "deposit__crossref_configuration__journal_periods__journal"
ITEM_USER_LOOKUP = "deposit__crossref_configuration__crossref_accounts__users"


def get_user_items(user):
    return filter_by_user(
        DOIDepositItem.objects.all(), user, ITEM_JOURNAL_LOOKUP, ITEM_USER_LOOKUP
    )


class DOIDepositItemFilterSet(WagtailFilterSet):
    doi_or_pid = django_filters.CharFilter(
        label=_("DOI or PID"), method="filter_doi_or_pid"
    )
    status = django_filters.ChoiceFilter(label=_("Status"), choices=choices.ITEM_STATUS)
    deposit_status = django_filters.ChoiceFilter(
        label=_("Deposit status"),
        choices=choices.DEPOSIT_STATUS,
        field_name="deposit__status",
    )
    trigger = django_filters.ChoiceFilter(
        label=_("Trigger"), choices=choices.DEPOSIT_TRIGGER, field_name="deposit__trigger"
    )
    crossref_configuration = django_filters.ModelChoiceFilter(
        label=_("DOI prefix"),
        queryset=CrossRefConfiguration.objects.order_by("prefix"),
        field_name="deposit__crossref_configuration",
    )
    depositor = django_filters.ModelChoiceFilter(
        label=_("DOI depositor"),
        queryset=DOIDepositor.objects.order_by("name"),
        field_name="deposit__depositor",
    )
    collection = django_filters.ModelChoiceFilter(
        label=_("Collection"),
        queryset=Collection.objects.order_by("acron3"),
        field_name="journal__scielojournal__collection",
        distinct=True,
    )
    journal = django_filters.CharFilter(
        label=_("Journal (title, acronym or ISSN)"), method="filter_journal"
    )
    publication_year = django_filters.NumberFilter(label=_("Publication year"))
    deposit_date = django_filters.DateFromToRangeFilter(
        label=_("Deposit date"),
        field_name="deposit__deposit_date",
        widget=DateRangePickerWidget,
    )
    is_new_registration = django_filters.BooleanFilter(label=_("New registration"))

    class Meta:
        model = DOIDepositItem
        fields = []

    def filter_journal(self, queryset, name, value):
        value = value.strip()
        return queryset.filter(
            Q(journal__title__icontains=value)
            | Q(journal__scielojournal__journal_acron__iexact=value)
            | Q(journal__scielojournal__issn_scielo=value)
            | Q(journal__official__issn_print=value)
            | Q(journal__official__issn_electronic=value)
        ).distinct()

    def filter_doi_or_pid(self, queryset, name, value):
        value = value.strip()
        return queryset.filter(
            Q(doi__iexact=value) | Q(article__pid_v2=value) | Q(article__pid_v3=value)
        )


def get_deposit_inspect_url(item):
    return reverse(
        "wagtailsnippets_doi_manager_doideposit:inspect", args=[quote(item.deposit_id)]
    )


class DOIReportView(ReportView):
    permission_policy = ModelPermissionPolicy(DOIDeposit)
    any_permission_required = ["view", "add", "change"]
    header_icon = "link"


class DOIRegistrationResultsReportView(DOIReportView):
    page_title = _("DOI registration results")
    filterset_class = DOIDepositItemFilterSet
    index_url_name = "doi_manager_reports:results"
    index_results_url_name = "doi_manager_reports:results_results"

    columns = [
        TitleColumn("doi", label=_("DOI"), get_url=get_deposit_inspect_url),
        Column("pid_v2", label=_("PID v2")),
        Column("journal", label=_("Journal")),
        Column("publication_year", label=_("Publication year")),
        Column("prefix", label=_("DOI prefix"), accessor="deposit.crossref_configuration"),
        DateColumn("deposit_date", label=_("Deposit date"), accessor="deposit.deposit_date"),
        Column("trigger", label=_("Trigger"), accessor="deposit.get_trigger_display"),
        Column("status", label=_("Status"), accessor="get_status_display"),
        Column("is_new_registration", label=_("New registration")),
        Column("message", label=_("Message")),
    ]

    list_export = [
        "doi",
        "pid_v2",
        "pid_v3",
        "journal",
        "publication_year",
        "record_type",
        "deposit.crossref_configuration",
        "deposit.depositor",
        "deposit.deposit_date",
        "deposit.trigger",
        "deposit.status",
        "status",
        "is_new_registration",
        "message",
    ]
    export_headings = {
        "doi": _("DOI"),
        "pid_v2": _("PID v2"),
        "pid_v3": _("PID v3"),
        "journal": _("Journal"),
        "publication_year": _("Publication year"),
        "record_type": _("Record type"),
        "deposit.crossref_configuration": _("DOI prefix"),
        "deposit.depositor": _("DOI depositor"),
        "deposit.deposit_date": _("Deposit date"),
        "deposit.trigger": _("Trigger"),
        "deposit.status": _("Deposit status"),
        "status": _("Status"),
        "is_new_registration": _("New registration"),
        "message": _("Message"),
    }

    @cached_property
    def header_buttons(self):
        query = self.request.GET.copy()
        query.pop("p", None)
        url = reverse("doi_manager_reports:export_id")
        if query:
            url = f"{url}?{query.urlencode()}"
        return [HeaderButton(_("Export ID file"), url=url, icon_name="download")]

    def get_queryset(self):
        return (
            get_user_items(self.request.user)
            .select_related(
                "journal", "deposit__crossref_configuration", "deposit__depositor"
            )
            .annotate(pid_v2=F("article__pid_v2"), pid_v3=F("article__pid_v3"))
            .order_by("-deposit__deposit_date", "-deposit__created", "doi")
        )


class FeeTable:
    """
    Taxas em memória, para calcular o custo de muitos registros
    """

    def __init__(self):
        self.fees = list(DOIRegistrationFee.objects.all())

    def get(self, record_type, date):
        for fee in self.fees:
            if (
                fee.record_type == record_type
                and fee.start_date <= date
                and (fee.end_date is None or date <= fee.end_date)
            ):
                return fee


def aggregate_expenses(items):
    """
    Custos por mês do depósito e responsável: registros novos recentes e
    antigos (cobrados pela taxa vigente na data do depósito) e atualizações
    (não cobradas), como DOIInvoice.calculate
    """
    fees = FeeTable()
    rows = {}
    items = DOIInvoice.annotate_is_update(
        items.filter(status=choices.ITEM_STATUS_SUCCESS, deposit__deposit_date__isnull=False)
    ).select_related("deposit__depositor")
    for item in items:
        deposit_date = timezone.localtime(item.deposit.deposit_date)
        depositor = item.deposit.depositor
        key = (deposit_date.strftime("%Y-%m"), depositor.pk if depositor else None)
        row = rows.setdefault(
            key,
            {
                "month": key[0],
                "depositor": str(depositor or "-"),
                "current": 0,
                "backfile": 0,
                "updates": 0,
                "without_fee": 0,
                "amount": Decimal("0"),
                "currencies": set(),
            },
        )
        if item.is_update:
            row["updates"] += 1
            continue
        fee = fees.get(item.record_type, deposit_date.date())
        if not fee:
            row["without_fee"] += 1
            continue
        category = item.content_category(fee.current_years)
        row[category] += 1
        row["amount"] += fee.get_unit_fee(category)
        row["currencies"].add(fee.currency)
    result = []
    for key in sorted(rows, key=lambda k: (k[0], rows[k]["depositor"]), reverse=True):
        row = rows[key]
        row["currency"] = ", ".join(sorted(row.pop("currencies")))
        row["total"] = row["current"] + row["backfile"] + row["updates"] + row["without_fee"]
        result.append(row)
    return result


class DOIExpensesFilterSet(WagtailFilterSet):
    crossref_configuration = django_filters.ModelChoiceFilter(
        label=_("DOI prefix"),
        queryset=CrossRefConfiguration.objects.order_by("prefix"),
        field_name="deposit__crossref_configuration",
    )
    depositor = django_filters.ModelChoiceFilter(
        label=_("DOI depositor"),
        queryset=DOIDepositor.objects.order_by("name"),
        field_name="deposit__depositor",
    )
    deposit_date = django_filters.DateFromToRangeFilter(
        label=_("Deposit date"),
        field_name="deposit__deposit_date",
        widget=DateRangePickerWidget,
    )

    class Meta:
        model = DOIDepositItem
        fields = []


class DOIExpensesReportView(DOIReportView):
    page_title = _("DOI expenses")
    filterset_class = DOIExpensesFilterSet
    index_url_name = "doi_manager_reports:expenses"
    index_results_url_name = "doi_manager_reports:expenses_results"

    columns = [
        Column("month", label=_("Month")),
        Column("depositor", label=_("DOI depositor")),
        Column("current", label=_("New: current content")),
        Column("backfile", label=_("New: backfile content")),
        Column("updates", label=_("Updates (not charged)")),
        Column("without_fee", label=_("New without registration fee")),
        Column("total", label=_("Registered DOI")),
        Column("amount", label=_("Amount")),
        Column("currency", label=_("Currency")),
    ]
    list_export = [
        "month",
        "depositor",
        "current",
        "backfile",
        "updates",
        "without_fee",
        "total",
        "amount",
        "currency",
    ]
    export_headings = {
        "month": _("Month"),
        "depositor": _("DOI depositor"),
        "current": _("New: current content"),
        "backfile": _("New: backfile content"),
        "updates": _("Updates (not charged)"),
        "without_fee": _("New without registration fee"),
        "total": _("Registered DOI"),
        "amount": _("Amount"),
        "currency": _("Currency"),
    }

    def get_queryset(self):
        return get_user_items(self.request.user)

    def get_filtered_queryset(self):
        return aggregate_expenses(super().get_filtered_queryset())


def export_id_lines(items):
    """
    Linhas no formato ID do ISIS (export2id do doi_request): para cada DOI
    registrado com sucesso, o PID v2 do artigo (v880), o DOI (v001, v237) e
    o tipo (v003 art); para os DOIs das referências resolvidos pela
    Crossref, o PID v2 seguido do número da referência com 5 dígitos.
    Para cada DOI, vale o depósito mais recente
    """
    items = (
        items.filter(status=choices.ITEM_STATUS_SUCCESS, article__pid_v2__isnull=False)
        .exclude(article__pid_v2="")
        .select_related("article")
        .order_by("article__pid_v2", Lower("doi"), "-deposit__deposit_date", "-pk")
    )
    seen = set()
    ndx = 0
    for item in items.iterator():
        key = item.doi.lower()
        if key in seen:
            continue
        seen.add(key)
        pid = item.article.pid_v2
        ndx += 1
        yield f"!ID {ndx}"
        yield f"!v880!{pid}"
        yield f"!v001!{item.doi}"
        yield f"!v237!{item.doi}"
        yield "!v003!art"
        for number, ref_doi in item.resolved_citations or []:
            if number is None or not ref_doi:
                continue
            ndx += 1
            yield f"!ID {ndx}"
            yield f"!v880!{pid}{int(number):05d}"
            yield f"!v001!{ref_doi}"
            yield "!v003!ref"
            yield f"!v237!{ref_doi}"


def get_export_id_items(request):
    """
    Itens do escopo do usuário com os filtros do relatório de resultados
    """
    filterset = DOIDepositItemFilterSet(request.GET, queryset=get_user_items(request.user))
    if filterset.is_valid():
        return filterset.qs
    return get_user_items(request.user)
