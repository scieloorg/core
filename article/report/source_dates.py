from django.db.models import Count, Max, Min
from django.db.models.functions import Substr

from article.models import ArticleSource


def monthly_source_date_range():
    """
    Agrupa ArticleSource por ano-mês de source_date (YYYY-MM) e retorna,
    para cada mês, a data menos recente, a mais recente e o total de fontes.

    source_date é texto (YYYY-MM-DD ou ISO 8601), por isso o mês é
    obtido pelos 7 primeiros caracteres.
    """
    return (
        ArticleSource.objects.annotate(ano_mes=Substr("source_date", 1, 7))
        .values("ano_mes")
        .annotate(
            menos_recente=Min("source_date"),
            mais_recente=Max("source_date"),
            total=Count("id"),
        )
        .order_by("ano_mes")
    )
