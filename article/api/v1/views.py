from rest_framework import viewsets

from article import models

from .serializers import ArticleSerializer, CreditSerializer


class ArticleViewSet(viewsets.ModelViewSet):
    serializer_class = ArticleSerializer
    http_method_names = ["get"]
    queryset = models.Article.objects.all()

    def get_queryset(self):
        queryset = models.Article.objects.all()
        doi_prefix = self.request.query_params.get("doi_prefix", None)
        if doi_prefix is not None:
            queryset = queryset.filter(doi__value__startswith=doi_prefix)
        return queryset


class CreditViewSet(viewsets.ModelViewSet):
    serializer_class = CreditSerializer
    http_method_names = ["get"]
    queryset = models.Credit.objects.all()

    def get_queryset(self):
        queryset = models.Credit.objects.select_related("contrib_person")
        pid = self.request.query_params.get("pid", None)
        if pid is not None:
            queryset = queryset.filter(contrib_person__article__pid_v3=pid)
        return queryset
