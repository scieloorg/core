from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils.translation import gettext
from wagtail.snippets.models import get_snippet_models

from collection.filters import CollectionRelatedFilterSet
from collection.models import Collection
from journal.models import Journal, SciELOJournal
from journal.wagtail_hooks import JournalFilterSet

User = get_user_model()


class CollectionFiltersTest(TestCase):
    def setUp(self):
        user = User.objects.create(username="tester")
        self.scl = Collection.objects.create(
            acron3="scl", main_name="Brasil", creator=user
        )
        self.arg = Collection.objects.create(
            acron3="arg", main_name="Argentina", creator=user
        )
        self.journal = Journal.objects.create(title="Revista A", creator=user)
        Journal.objects.create(title="Revista B", creator=user)
        SciELOJournal.objects.create(
            journal=self.journal,
            collection=self.scl,
            journal_acron="ra",
            issn_scielo="1234-5678",
            creator=user,
        )

    def test_admin_collection_filters_are_standardized(self):
        checked = set()
        for model in get_snippet_models():
            index_view = model.snippet_viewset.index_view
            filterset_class = index_view.view_class(
                **index_view.view_initkwargs
            ).filterset_class
            if not filterset_class:
                continue
            for name, filter_ in filterset_class.base_filters.items():
                queryset = getattr(filter_, "queryset", None)
                if getattr(queryset, "model", None) is not Collection:
                    continue
                with self.subTest(model=model.__name__, filter=name):
                    checked.add(model.__name__)
                    self.assertTrue(
                        issubclass(filterset_class, CollectionRelatedFilterSet)
                    )
                    self.assertEqual(str(filter_.label), gettext("Collection"))
                    self.assertEqual(list(queryset), [self.arg, self.scl])
        self.assertLessEqual(
            {"AMArticle", "Article", "Issue", "Journal", "PidProviderXML"}, checked
        )

    def test_filter_by_reverse_relation(self):
        filterset = JournalFilterSet(
            {"scielojournal__collection": self.scl.pk}, queryset=Journal.objects.all()
        )
        self.assertTrue(filterset.is_valid(), filterset.errors)
        self.assertEqual(list(filterset.qs), [self.journal])
