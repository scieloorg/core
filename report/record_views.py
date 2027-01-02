"""Relatórios da área administrativa sobre PidProviderXML, ArticleSource e Article."""

import csv

from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django.views.generic import TemplateView
from wagtail.admin.menu import MenuItem
from wagtail.permission_policies import ModelPermissionPolicy

from report import record_distribution
from report.forms import RecordDistributionFilterForm


class RecordReportView(TemplateView):
    """
    Base dos relatórios: permissão, filtros, página e CSV.

    Subclasses definem os atributos abaixo, build_report, csv_header e csv_values.
    """

    slug = None
    url_name = None
    title = None
    description = None
    sources = ()
    # template das células de valores de uma linha
    cells_template = None

    @classmethod
    def user_can_view(cls, user):
        """Exige alguma permissão em cada modelo que o relatório consulta."""
        return all(
            ModelPermissionPolicy(source.model).user_has_any_permission(
                user, ["add", "change", "delete", "view"]
            )
            for source in cls.sources
        )

    def dispatch(self, request, *args, **kwargs):
        if not self.user_can_view(request.user):
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)

    def build_report(self, **filters):
        raise NotImplementedError

    def get(self, request, *args, **kwargs):
        form = RecordDistributionFilterForm(request.GET)
        # com filtro inválido, mostra o erro em vez de um resultado enganoso
        report = self.build_report(**form.cleaned_data) if form.is_valid() else None
        if report and request.GET.get("format") == "csv":
            return self.render_csv(report)
        return self.render_to_response(self.get_context_data(form=form, report=report))

    def get_context_data(self, **kwargs):
        query = self.request.GET.copy()
        query.pop("format", None)
        group_by = getattr(kwargs["form"], "cleaned_data", {}).get("group_by")
        dimensions = record_distribution.GROUP_BY_DIMENSIONS.get(group_by, ())
        return super().get_context_data(
            header_title=self.title,
            page_title=self.title,
            header_icon="table",
            description=self.description,
            cells_template=self.cells_template,
            query_string=query.urlencode(),
            show_collection=record_distribution.DIMENSION_COLLECTION in dimensions,
            show_year=record_distribution.DIMENSION_YEAR in dimensions,
            **kwargs,
        )

    def csv_header(self, report):
        """Nomes das colunas de valores, na ordem de csv_values."""
        raise NotImplementedError

    def csv_values(self, row):
        raise NotImplementedError

    def render_csv(self, report):
        response = HttpResponse(content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="{self.slug}.csv"'
        writer = csv.writer(response, delimiter=";")
        writer.writerow(["collection", "year", *self.csv_header(report)])
        for row in report["rows"]:
            writer.writerow(
                [row["collection"] or "", row["year"] or "", *self.csv_values(row)]
            )
        writer.writerow(["total", "", *self.csv_values(report["totals"])])
        return response


class StatusDistributionView(RecordReportView):
    """Relatório de um único modelo: quantidade e porcentagem por status."""

    template_name = "report/record_distribution.html"
    cells_template = "report/includes/record_distribution_cells.html"

    def build_report(self, **filters):
        (source,) = self.sources
        return record_distribution.build_distribution(source, **filters)

    def csv_header(self, report):
        header = []
        for status, _label in report["columns"]:
            status = status or "not-informed"
            header.extend([status, f"{status} (%)"])
        return header + ["total"]

    def csv_values(self, row):
        values = []
        for cell in row["cells"]:
            values.extend([cell["count"], cell["percent"]])
        return values + [row["total"]]


class PidProviderXMLDistributionView(StatusDistributionView):
    slug = "pid-provider-xml-distribution"
    url_name = "report_pid_provider_xml_distribution"
    title = _("PID Provider XML by status")
    description = _(
        "Number of PID Provider XML records in each processing status (proc_status)."
    )
    sources = (record_distribution.PID_PROVIDER_XML,)


class ArticleSourceDistributionView(StatusDistributionView):
    slug = "article-source-distribution"
    url_name = "report_article_source_distribution"
    title = _("Article sources by status")
    description = _(
        "Number of article sources in each status. The publication year comes from "
        "the related PID Provider XML, so sources without this link appear as “No year”."
    )
    sources = (record_distribution.ARTICLE_SOURCE,)


class ArticleDistributionView(StatusDistributionView):
    slug = "article-distribution"
    url_name = "report_article_distribution"
    title = _("Articles by status")
    description = _(
        "Number of articles in each data status (data_status). The collections are "
        "those of the article's journal."
    )
    sources = (record_distribution.ARTICLE,)


class RecordComparisonView(RecordReportView):
    """Totais dos três modelos lado a lado, sem detalhe de status."""

    slug = "record-comparison"
    url_name = "report_record_comparison"
    title = _("Comparison of record totals")
    description = _(
        "Totals of PID Provider XML, article sources and articles side by side. "
        "PID Provider XML is the reference: the difference shows how many records "
        "each of the others has above or below it. It is natural that not every "
        "record has an article source."
    )
    sources = record_distribution.COMPARED_SOURCES
    template_name = "report/record_comparison.html"
    cells_template = "report/includes/record_comparison_cells.html"

    def build_report(self, **filters):
        return record_distribution.build_comparison(**filters)

    def csv_header(self, report):
        header = []
        for (slug, _label), cell in zip(report["columns"], report["totals"]["cells"]):
            header.append(slug)
            if cell["difference"] is not None:
                header.append(f"{slug} (difference)")
        return header

    def csv_values(self, row):
        values = []
        for cell in row["cells"]:
            values.append(cell["count"])
            if cell["difference"] is not None:
                values.append(cell["difference"])
        return values


# Para adicionar um relatório, inclua a view aqui: a URL e o item de menu
# são criados a partir desta lista (ver report/wagtail_hooks.py)
RECORD_REPORT_VIEWS = (
    PidProviderXMLDistributionView,
    ArticleSourceDistributionView,
    ArticleDistributionView,
    RecordComparisonView,
)


class RecordReportMenuItem(MenuItem):
    """Item do menu Relatórios, visível só para quem pode abrir o relatório."""

    def __init__(self, view, **kwargs):
        self.view = view
        super().__init__(
            view.title,
            reverse(view.url_name),
            name=view.slug,
            icon_name="table",
            **kwargs,
        )

    def is_shown(self, request):
        return self.view.user_can_view(request.user)
