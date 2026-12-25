from django.utils.functional import cached_property
from django.utils.translation import gettext_lazy as _
from django_filters.filterset import filterset_factory
from wagtail.admin.filters import WagtailFilterSet

from collection.models import Collection


class CollectionRelatedFilterSet(WagtailFilterSet):
    """
    FilterSet que padroniza rótulo e opções de todo filtro cujo campo aponta
    para Collection, direto ("collection") ou por relação
    ("journal__scielojournal__collection").
    """

    @classmethod
    def filter_for_lookup(cls, field, lookup_type):
        filter_class, params = super().filter_for_lookup(field, lookup_type)
        if field.related_model is Collection and "queryset" in params:
            params["queryset"] = Collection.objects.order_by("acron3")
            # sem rótulo explícito, relações reversas aparecem como "[invalid name]"
            params["label"] = _("Collection")
        return filter_class, params


class CollectionFilterViewSetMixin:
    """
    Aplica CollectionRelatedFilterSet aos campos de list_filter do ViewSet.
    """

    @cached_property
    def filterset_class(self):
        return filterset_factory(
            self.model, filterset=CollectionRelatedFilterSet, fields=self.list_filter
        )
