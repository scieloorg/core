"""
Eliminação de um PID v3, por comando do Upload, com tudo o que está ligado a
ele. O Core não avalia o pedido: a decisão é de quem elimina no Upload.

Caso típico: por falta de dados essenciais, o documento não foi reconhecido
como o já registrado e recebeu outro PID v3. Eliminado só no Upload, o PID v3
voltaria no próximo registro do documento, porque é o Core que o atribui.

O que é apagado:

- PIDs alternativos, PIDs v2 por coleção, versões do XML e correções de PID v2
  (``PidProviderXML.delete_queryset``);
- artigos, com o que depende deles, e fontes de artigo (``ArticleSource``), que
  registrariam o PID v3 de novo se fossem reprocessadas.

O que é mantido, sem o vínculo: o histórico de registros
(``PidProviderXMLRegistration``), os dados do ArticleMeta (``AMArticle``) e os
arquivos. Cada eliminação fica registrada em ``PidV3Elimination``.
"""

from django.db import transaction
from django.db.models import Q

from article.models import (
    Article,
    ArticleAvailability,
    ArticleFormat,
    ArticleSource,
    DocumentAbstract,
)
from pid_provider.models import PidProviderXML, PidV3Elimination

ELIMINATED = "eliminated"
NOT_FOUND = "not_found"


def get_articles(records, pid_v3):
    """Os artigos dos registros e o do pid v3 que ainda não tem vínculo."""
    return Article.objects.filter(
        Q(pp_xml__in=records) | Q(pp_xml__isnull=True, pid_v3=pid_v3)
    )


def delete_articles(articles):
    """
    Apaga os artigos e os dados que só existem por causa deles, inclusive os
    que o banco manteria sem o vínculo (on_delete=SET_NULL).
    """
    for model in (DocumentAbstract, ArticleFormat, ArticleAvailability):
        model.objects.filter(article__in=articles).delete()
    articles.delete()


def describe_record(record):
    """Identificação do registro, que fica na auditoria após a eliminação."""
    return {
        "id": record.id,
        "pkg_name": record.pkg_name,
        "v2": record.v2,
        "aop_pid": record.aop_pid,
        "main_doi": record.main_doi,
        "collection_pids_v2": list(
            record.collection_pids_v2.values_list("collection__acron3", "pid_v2")
        ),
    }


def eliminate_pid_v3(user, pid_v3):
    """
    Elimina os registros e os artigos com ``pid_v3``, por inteiro ou, se houver
    erro, não altera nada. A auditoria é gravada na mesma transação.

    Se o pid v3 não está registrado, não há o que fazer: o comando pode ser
    repetido sem risco.
    """
    with transaction.atomic():
        # of: current_version, do select_related do manager, pode ser nulo
        records = list(
            PidProviderXML.objects.select_for_update(of=("self",)).filter(v3=pid_v3)
        )
        # ids: os vínculos usados na seleção são apagados com os registros
        articles = Article.objects.filter(
            pk__in=list(get_articles(records, pid_v3).values_list("pk", flat=True))
        )
        total_articles = articles.count()
        if not records and not total_articles:
            return {"pid_v3": pid_v3, "record_status": NOT_FOUND}

        PidV3Elimination.objects.create(
            creator=user,
            pid_v3=pid_v3,
            total_records=len(records),
            total_articles=total_articles,
            detail={
                "records": [describe_record(record) for record in records],
                "articles": list(articles.values("id", "pid_v3", "pid_v2")),
            },
        )
        delete_articles(articles)
        ArticleSource.objects.filter(pid_provider_xml__in=records).delete()
        PidProviderXML.delete_queryset(
            PidProviderXML.objects.filter(pk__in=[record.pk for record in records])
        )
    return {
        "pid_v3": pid_v3,
        "record_status": ELIMINATED,
        "total_records": len(records),
        "total_articles": total_articles,
    }
