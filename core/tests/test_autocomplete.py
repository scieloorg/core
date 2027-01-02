from django.apps import apps
from django.contrib.auth import get_user_model
from django.test import TestCase


class AutocompleteSearchTestCase(TestCase):
    """
    A view de busca do wagtail-autocomplete chama
    autocomplete_custom_queryset_filter(query, request=request) e exige um
    queryset do próprio modelo.
    """

    def setUp(self):
        self.client.force_login(
            get_user_model().objects.create_superuser(username="adm", password="x")
        )

    def test_search_works_for_every_autocomplete_model(self):
        models = [
            model
            for model in apps.get_models()
            # nenhum campo tem um proxy como destino
            if not model._meta.proxy
            and (
                hasattr(model, "autocomplete_custom_queryset_filter")
                or hasattr(model, "autocomplete_search_field")
            )
        ]
        self.assertTrue(models)
        for model in models:
            with self.subTest(model=model._meta.label):
                response = self.client.post(
                    "/admin/autocomplete/search/",
                    {"type": model._meta.label, "query": "a"},
                )
                self.assertEqual(200, response.status_code)
