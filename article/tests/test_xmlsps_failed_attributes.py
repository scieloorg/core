"""
Article.errors["failed_attributes"]: atributos com erro na carga do XML.
"""

from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from article.models import Article
from article.sources.xmlsps import FailedAttributes, add_error, load_article
from article.tests.test_xmlsps_load_article import XML, XMLToArticleTestCase
from article.wagtail_hooks import ArticleFilterSet


class FailedAttributesTest(SimpleTestCase):
    def test_no_errors(self):
        errors = []
        failed = FailedAttributes(errors)
        failed.start("titles")
        failed.start("keywords")
        self.assertEqual([], failed.names())

    def test_errors_count_for_the_attribute_being_loaded(self):
        errors = []
        failed = FailedAttributes(errors)
        failed.start("titles")
        failed.start("keywords")
        # erro de função auxiliar chamada durante a carga de keywords
        add_error(errors, "get_or_create_language", ValueError("x"))
        failed.start("doi")
        self.assertEqual(["keywords"], failed.names())

    def test_last_attribute_and_repeated_attribute(self):
        errors = []
        failed = FailedAttributes(errors)
        failed.start("pids")
        add_error(errors, "set_pids", ValueError("x"))
        failed.start("counts")
        failed.start("pids")
        add_error(errors, "load_article", ValueError("no pid v2"))
        self.assertEqual(["pids"], failed.names())

    def test_errors_before_any_attribute_are_ignored(self):
        errors = []
        failed = FailedAttributes(errors)
        add_error(errors, "load_article", ValueError("x"))
        failed.start("journal")
        self.assertEqual([], failed.names())


class LoadArticleFailedAttributesTest(XMLToArticleTestCase):
    def load_with_keyword_error(self, pp_xml):
        with patch(
            "article.sources.xmlsps.Keyword.create_or_update",
            side_effect=ValueError("keyword error"),
        ):
            return load_article(self.user, pp_xml=pp_xml)

    def test_error_in_one_attribute(self):
        article = self.load_with_keyword_error(self.create_pp_xml(XML))
        article.refresh_from_db()
        self.assertEqual(["keywords"], article.errors["failed_attributes"])
        self.assertFalse(article.valid)

    def test_reload_without_errors_clears_failed_attributes(self):
        pp_xml = self.create_pp_xml(XML)
        self.load_with_keyword_error(pp_xml)

        article = load_article(self.user, pp_xml=pp_xml)
        article.refresh_from_db()
        self.assertNotIn("failed_attributes", article.errors)
        self.assertTrue(article.valid)


class ArticleFilterSetTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        Article.objects.create(
            pid_v3="failed-kwd", errors={"failed_attributes": ["keywords", "doi"]}
        )
        Article.objects.create(
            pid_v3="failed-doi", errors={"failed_attributes": ["doi"]}
        )
        Article.objects.create(pid_v3="loaded", errors={"messages": ["ok"]})

    def filtered(self, value):
        return set(
            ArticleFilterSet(
                {"failed_attributes": value}, queryset=Article.objects.all()
            ).qs.values_list("pid_v3", flat=True)
        )

    def test_filter_by_failed_attribute(self):
        self.assertEqual({"failed-kwd"}, self.filtered("keywords"))
        self.assertEqual({"failed-kwd", "failed-doi"}, self.filtered("doi"))

    def test_without_value(self):
        self.assertEqual({"failed-kwd", "failed-doi", "loaded"}, self.filtered(""))

    def test_unknown_attribute_is_not_an_option(self):
        filterset = ArticleFilterSet(
            {"failed_attributes": "unknown"}, queryset=Article.objects.all()
        )
        self.assertFalse(filterset.is_valid())


class ArticleFailedAttributesColumnTest(SimpleTestCase):
    def test_lists_failed_attributes(self):
        article = Article(errors={"failed_attributes": ["keywords", "doi"]})
        self.assertEqual("keywords, doi", article.failed_attributes())

    def test_without_failed_attributes(self):
        self.assertEqual("", Article(errors=None).failed_attributes())
        self.assertEqual("", Article(errors={"messages": ["ok"]}).failed_attributes())


class ArticleAdminListTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = get_user_model().objects.create_superuser(
            "admin", "admin@example.com", "password"
        )
        Article.objects.create(
            pid_v3="failed-kwd", errors={"failed_attributes": ["keywords", "doi"]}
        )
        Article.objects.create(pid_v3="loaded", errors={"messages": ["ok"]})

    def test_column_and_filter(self):
        self.client.force_login(self.admin)
        response = self.client.get(
            reverse("wagtailsnippets_article_article:list"),
            {"failed_attributes": "keywords"},
        )
        self.assertEqual(200, response.status_code)
        self.assertContains(response, "Attributes with load errors")
        self.assertContains(response, "keywords, doi")
        self.assertContains(response, '<option value="legacy_keys">')
        self.assertEqual(
            ["failed-kwd"], [obj.pid_v3 for obj in response.context["object_list"]]
        )
