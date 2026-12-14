"""
Relatório de itens (URLs) indisponíveis.

Reverifica a disponibilidade dos artigos cuja verificação, por coleção, foi
feita há mais de ``days`` dias e gera um relatório (CSV em ReportCSV) das
URLs indisponíveis dos itens reverificados.

Usado por article.tasks.task_recheck_article_availability.
"""

import csv
import sys
from datetime import timedelta
from io import StringIO
from uuid import uuid4

from django.core.files.base import ContentFile
from django.db.models import Exists, Min, OuterRef
from django.utils import timezone

from article.models import AMArticle, Article, ArticleAvailability
from collection.models import Collection
from journal.models import SciELOJournal
from report.models import ReportCSV
from tracker.models import UnexpectedEvent

# Erros que não indicam indisponibilidade real (resultado esperado da
# configuração da coleção), fora do relatório de itens indisponíveis
AVAILABILITY_EXPECTED_ERRORS = ("CollectionInactive", "PlatformMismatch")

UNAVAILABLE_ITEMS_COLUMNS = [
    "collection",
    "journal_acron",
    "pid_v3",
    "pid_v2",
    "format",
    "lang",
    "url",
    "error",
    "checked_at",
]


def select_outdated_availability(
    days,
    collection_acron_list=None,
    journal_acron_list=None,
    from_pub_year=None,
    until_pub_year=None,
    pub_year_list=None,
    limit=None,
):
    """
    Pares (article_id, collection_id) cuja verificação de disponibilidade
    mais antiga foi feita há mais de ``days`` dias, dos mais antigos para os
    mais recentes.

    from_pub_year / until_pub_year: intervalo (inclusivo) do ano de
    publicação do artigo (Article.pub_date_year).
    pub_year_list: alternativa ao intervalo, anos específicos
    (ex.: [2001, 2010, 2025]). Se informado junto com o intervalo, ambos
    os filtros se aplicam.
    journal_acron_list: acrônimos do periódico na coleção do par (o mesmo
    periódico pode ter acrônimos diferentes em cada coleção).
    """
    cutoff = timezone.now() - timedelta(days=days)
    params = {
        "updated__lt": cutoff,
        "article__isnull": False,
        "collection__isnull": False,
    }
    if collection_acron_list:
        params["collection__acron3__in"] = collection_acron_list
    if from_pub_year:
        params["article__pub_date_year__gte"] = str(from_pub_year)
    if until_pub_year:
        params["article__pub_date_year__lte"] = str(until_pub_year)
    if pub_year_list:
        params["article__pub_date_year__in"] = [str(y) for y in pub_year_list]

    qs = ArticleAvailability.objects.filter(**params)
    if journal_acron_list:
        matching_journal = SciELOJournal.objects.filter(
            journal_id=OuterRef("article__journal_id"),
            collection_id=OuterRef("collection_id"),
            journal_acron__in=journal_acron_list,
        )
        qs = qs.filter(Exists(matching_journal))

    qs = (
        qs.values("article_id", "collection_id")
        .annotate(oldest=Min("updated"))
        .order_by("oldest")
    )
    if limit:
        qs = qs[:limit]
    return [(item["article_id"], item["collection_id"]) for item in qs]


def recheck_availability(user, pairs, timeout=None):
    """
    Verifica novamente (force_update) a disponibilidade de cada par
    (article_id, collection_id). Erros são registrados por
    Article.check_availability e não interrompem os demais.

    Returns:
        dict com as listas de pares efetivamente verificados ("checked"),
        ignorados por não haver XML local utilizável ("skipped") e com
        falha na verificação ("failed")
    """
    result = {"checked": [], "skipped": [], "failed": []}
    collections = {c.id: c for c in Collection.objects.filter(id__in={c for _, c in pairs})}
    article = None
    for article_id, collection_id in sorted(pairs):
        pair = (article_id, collection_id)
        try:
            if not article or article.id != article_id:
                article = Article.objects.select_related("journal", "pp_xml").get(
                    id=article_id
                )
            if not article.is_pp_xml_valid():
                result["skipped"].append(pair)
                continue
            # check_availability retorna None quando a verificação falha
            checked = article.check_availability(
                user,
                force_update=True,
                timeout=timeout,
                collection=collections[collection_id],
            )
        except Exception as e:
            checked = None
            exc_type, exc_value, exc_traceback = sys.exc_info()
            UnexpectedEvent.create(
                action="article.report.unavailable_items.recheck_availability",
                item=f"{article_id} {collection_id}",
                exception=e,
                exc_traceback=exc_traceback,
                detail={"article_id": article_id, "collection_id": collection_id},
            )
        result["failed" if checked is None else "checked"].append(pair)
    return result


def get_unavailable_items(pairs, batch_size=1000):
    """
    Linhas (dict com UNAVAILABLE_ITEMS_COLUMNS) das URLs indisponíveis dos
    pares (article_id, collection_id), exceto erros esperados
    (AVAILABILITY_EXPECTED_ERRORS).
    """
    pairs = set(pairs)
    article_ids = sorted({a for a, _ in pairs})
    for start in range(0, len(article_ids), batch_size):
        batch = article_ids[start : start + batch_size]
        pid_v2 = {
            (item["new_record_id"], item["collection_id"]): item["pid"]
            for item in AMArticle.objects.filter(new_record_id__in=batch).values(
                "new_record_id", "collection_id", "pid"
            )
        }
        journal_acron = {
            (item["journal_id"], item["collection_id"]): item["journal_acron"]
            for item in SciELOJournal.objects.filter(
                journal__article__id__in=batch
            ).values("journal_id", "collection_id", "journal_acron")
        }
        items = (
            ArticleAvailability.objects.filter(article_id__in=batch, available=False)
            .exclude(error__in=AVAILABILITY_EXPECTED_ERRORS)
            .select_related("article", "collection", "lang")
            .order_by("collection__acron3", "article_id", "url")
        )
        for item in items:
            key = (item.article_id, item.collection_id)
            if key not in pairs:
                continue
            yield {
                "collection": item.collection.acron3,
                "journal_acron": journal_acron.get(
                    (item.article.journal_id, item.collection_id)
                ),
                "pid_v3": item.article.pid_v3,
                "pid_v2": pid_v2.get(key),
                "format": item.fmt,
                "lang": item.lang and item.lang.code2,
                "url": item.url,
                "error": item.error,
                "checked_at": item.updated.isoformat() if item.updated else None,
            }


def build_csv(rows, columns):
    output = StringIO()
    writer = csv.DictWriter(output, fieldnames=columns)
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    return output.getvalue()


def generate_report(
    user,
    days,
    collection_acron_list=None,
    journal_acron_list=None,
    from_pub_year=None,
    until_pub_year=None,
    pub_year_list=None,
    limit=None,
    timeout=None,
):
    """
    Seleciona os pares (artigo, coleção) verificados há mais de ``days``
    dias, reverifica-os e grava em ReportCSV o relatório das URLs
    indisponíveis dos pares efetivamente verificados nesta execução.

    Returns:
        dict com totais (pares selecionados, verificados, ignorados, com
        falha e itens indisponíveis) e id do ReportCSV (None se não houve
        pares a verificar)
    """
    pairs = select_outdated_availability(
        days,
        collection_acron_list=collection_acron_list,
        journal_acron_list=journal_acron_list,
        from_pub_year=from_pub_year,
        until_pub_year=until_pub_year,
        pub_year_list=pub_year_list,
        limit=limit,
    )
    if not pairs:
        return {
            "selected": 0,
            "checked": 0,
            "skipped": 0,
            "failed": 0,
            "unavailable": 0,
            "report_id": None,
        }

    rechecked = recheck_availability(user, pairs, timeout=timeout)
    totals = {"selected": len(pairs)}
    totals.update({key: len(value) for key, value in rechecked.items()})

    rows = list(get_unavailable_items(rechecked["checked"]))
    columns = UNAVAILABLE_ITEMS_COLUMNS
    params = {
        "days": days,
        "collection_acron_list": collection_acron_list,
        "journal_acron_list": journal_acron_list,
        "from_pub_year": from_pub_year,
        "until_pub_year": until_pub_year,
        "pub_year_list": pub_year_list,
        "limit": limit,
        "timeout": timeout,
    }
    report = ReportCSV.create_or_update(
        journal=None,
        publication_year=None,
        # identificador único por execução: o título também compõe o caminho
        # do arquivo (limitado a 100 caracteres)
        title=f"Unavailable articles {timezone.now():%Y%m%d %H%M} {uuid4().hex[:6]}",
        columns={"columns": columns, "params": params, **totals},
        csv_data=ContentFile(build_csv(rows, columns).encode("utf-8")),
        user=user,
    )
    return {**totals, "unavailable": len(rows), "report_id": report.id}
