"""
Distribuição dos registros de PidProviderXML, ArticleSource e Article por
coleção, ano de publicação e status, e comparação dos totais dos três modelos.

Ano de publicação: a mesma regra nos três modelos, a de Article.pub_date_year
(ano da publicação online ou, na falta dele, ano do fascículo), para que os
totais sejam comparáveis.
"""

from dataclasses import dataclass

from django.db.models import Count, F, Model, Value
from django.db.models.expressions import Combinable
from django.db.models.functions import Coalesce, NullIf
from django.utils.translation import gettext_lazy as _

from article.choices import DATA_STATUS
from article.models import Article, ArticleSource
from pid_provider.choices import PPXML_STATUS
from pid_provider.models import PidProviderXML
from report.data_availability import make_row

GROUP_BY_YEAR = "year"
GROUP_BY_COLLECTION = "collection"
GROUP_BY_COLLECTION_AND_YEAR = "collection_year"

GROUP_BY_OPTIONS = (
    (GROUP_BY_YEAR, _("Publication year")),
    (GROUP_BY_COLLECTION, _("Collection")),
    (GROUP_BY_COLLECTION_AND_YEAR, _("Collection and publication year")),
)

DIMENSION_COLLECTION = "report_collection"
DIMENSION_YEAR = "report_year"

GROUP_BY_DIMENSIONS = {
    GROUP_BY_YEAR: (DIMENSION_YEAR,),
    GROUP_BY_COLLECTION: (DIMENSION_COLLECTION,),
    GROUP_BY_COLLECTION_AND_YEAR: (DIMENSION_COLLECTION, DIMENSION_YEAR),
}


def _filled(field):
    """Trata texto vazio como ausência de valor."""
    return NullIf(F(field), Value(""))


def _pid_provider_xml_year(prefix=""):
    return Coalesce(_filled(f"{prefix}article_pub_year"), _filled(f"{prefix}pub_year"))


@dataclass(frozen=True)
class RecordSource:
    """Como obter status, ano e coleção dos registros de um modelo."""

    slug: str
    label: str
    model: type[Model]
    status_field: str
    status_choices: tuple
    year: Combinable
    collection_field: str


PID_PROVIDER_XML = RecordSource(
    slug="pid_provider_xml",
    label=_("PID Provider XML"),
    model=PidProviderXML,
    status_field="proc_status",
    status_choices=PPXML_STATUS,
    year=_pid_provider_xml_year(),
    collection_field="collections",
)
ARTICLE_SOURCE = RecordSource(
    slug="article_source",
    label=_("Article Sources"),
    model=ArticleSource,
    status_field="status",
    status_choices=tuple(ArticleSource.StatusChoices.choices),
    # ArticleSource não tem ano: usa o do PidProviderXML vinculado
    year=_pid_provider_xml_year("pid_provider_xml__"),
    collection_field="collection",
)
ARTICLE = RecordSource(
    slug="article",
    label=_("Articles"),
    model=Article,
    status_field="data_status",
    status_choices=DATA_STATUS,
    year=_filled("pub_date_year"),
    # mesma regra do relatório público de disponibilidade de dados
    collection_field="journal__scielojournal__collection",
)

# PidProviderXML é o modelo principal: referência da comparação
REFERENCE_SOURCE = PID_PROVIDER_XML
COMPARED_SOURCES = (PID_PROVIDER_XML, ARTICLE_SOURCE, ARTICLE)


def _count(source, dimensions, collection=None, year_from=None, year_to=None):
    """
    Conta no banco os registros por status, em cada grupo.

    Retorna {(collection_acron3, year): {status: n}}; o item que não está em
    dimensions é None. Sem dimensions, há um único grupo: o total geral.
    """
    qs = source.model.objects.order_by()
    # o filtro vem antes de annotate para que ambos usem o mesmo join e o
    # agrupamento fique restrito à coleção escolhida
    if collection:
        qs = qs.filter(**{source.collection_field: collection})
    qs = qs.annotate(
        report_year=source.year,
        report_status=_filled(source.status_field),
    )
    if year_from:
        qs = qs.filter(report_year__gte=year_from)
    if year_to:
        qs = qs.filter(report_year__lte=year_to)
    if DIMENSION_COLLECTION in dimensions:
        qs = qs.annotate(report_collection=F(f"{source.collection_field}__acron3"))

    # o join com coleção pode repetir o registro; sem ele, distinct só custaria
    distinct = bool(collection) or DIMENSION_COLLECTION in dimensions
    data = qs.values(*dimensions, "report_status").annotate(
        n=Count("pk", distinct=distinct)
    )
    counts = {}
    for item in data:
        key = (item.get(DIMENSION_COLLECTION) or None, item.get(DIMENSION_YEAR))
        counts.setdefault(key, {})[item["report_status"]] = item["n"]
    return counts


def _sorted_keys(keys):
    """Coleções em ordem alfabética, anos em ordem decrescente; vazios por último."""
    by_year = sorted(keys, key=lambda key: key[1] or "", reverse=True)
    return sorted(by_year, key=lambda key: (key[0] is None, key[0] or ""))


def _grand_total(source, groups, dimensions, filters):
    """
    Total por status, com cada registro contado uma única vez.

    Ao agrupar por coleção, a soma das linhas repetiria os registros que estão
    em mais de uma coleção, por isso é feita outra consulta.
    """
    if DIMENSION_COLLECTION in dimensions and not filters.get("collection"):
        return _count(source, (), **filters).get((None, None), {})
    totals = {}
    for counts in groups.values():
        for status, n in counts.items():
            totals[status] = totals.get(status, 0) + n
    return totals


def _status_columns(source, totals):
    """
    Status previstos no modelo, mais os que só existem no banco (vazios ou
    fora das opções), para que a soma das colunas seja igual ao total.
    """
    columns = list(source.status_choices)
    known = dict(columns)
    extra = sorted((s for s in totals if s not in known), key=lambda s: s or "")
    return columns + [(s, s or _("Not informed")) for s in extra]


def build_distribution(source, group_by=GROUP_BY_YEAR, **filters):
    """
    Distribuição dos registros de source por status.

    filters: collection, year_from, year_to.

    Retorna dict com:
        columns: [(status, label), ...]
        rows: [{"collection", "year", "total",
                "cells": [{"status", "count", "percent"}]}]
        totals: como uma linha, sem coleção nem ano
    """
    dimensions = GROUP_BY_DIMENSIONS[group_by]
    groups = _count(source, dimensions, **filters)
    totals = _grand_total(source, groups, dimensions, filters)
    columns = _status_columns(source, totals)
    return {
        "columns": columns,
        "rows": [
            dict(
                make_row(year, groups[collection, year], columns), collection=collection
            )
            for collection, year in _sorted_keys(groups)
        ],
        "totals": dict(make_row(None, totals, columns), collection=None),
    }


def _comparison_cells(totals_by_slug):
    reference = totals_by_slug[REFERENCE_SOURCE.slug]
    return [
        {
            "count": totals_by_slug[source.slug],
            "difference": (
                None
                if source is REFERENCE_SOURCE
                else totals_by_slug[source.slug] - reference
            ),
        }
        for source in COMPARED_SOURCES
    ]


def build_comparison(group_by=GROUP_BY_YEAR, **filters):
    """
    Totais de cada modelo lado a lado, sem detalhe de status, com a diferença
    em relação a PidProviderXML.

    filters: collection, year_from, year_to.

    Retorna dict com:
        columns: [(slug, label), ...]
        rows: [{"collection", "year", "cells": [{"count", "difference"}]}]
        totals: como uma linha, sem coleção nem ano
    """
    dimensions = GROUP_BY_DIMENSIONS[group_by]
    groups = {}
    totals = {}
    for source in COMPARED_SOURCES:
        groups[source.slug] = _count(source, dimensions, **filters)
        totals[source.slug] = sum(
            _grand_total(source, groups[source.slug], dimensions, filters).values()
        )
    return {
        "columns": [(source.slug, source.label) for source in COMPARED_SOURCES],
        "rows": [
            {
                "collection": key[0],
                "year": key[1],
                "cells": _comparison_cells(
                    {
                        slug: sum(counts.get(key, {}).values())
                        for slug, counts in groups.items()
                    }
                ),
            }
            for key in _sorted_keys(set().union(*groups.values()))
        ],
        "totals": {
            "collection": None,
            "year": None,
            "cells": _comparison_cells(totals),
        },
    }
