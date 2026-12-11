"""
O timeout informado na coleta chega ao download do XML (ArticleSource) e à
verificação de disponibilidade das URLs (ArticleAvailability).
"""

import unittest
from unittest.mock import MagicMock, PropertyMock, patch

from article.models import Article, ArticleAvailability, ArticleSource


class ArticleSourceTimeoutTest(unittest.TestCase):
    def test_request_xml_passes_timeout_to_packtools(self):
        source = ArticleSource(url="https://www.scielo.br/j/abc/a/x/?format=xml")
        with patch("article.models.XMLWithPre.create") as mock_create, \
             patch.object(ArticleSource, "save_file"):
            mock_create.return_value = iter([MagicMock(sps_pkg_name="pkg")])

            source.request_xml(timeout=7)

        mock_create.assert_called_once_with(uri=source.url, timeout=7)

    def test_request_xml_without_timeout_uses_packtools_default(self):
        source = ArticleSource(url="https://www.scielo.br/j/abc/a/x/?format=xml")
        with patch("article.models.XMLWithPre.create") as mock_create, \
             patch.object(ArticleSource, "save_file"):
            mock_create.return_value = iter([MagicMock(sps_pkg_name="pkg")])

            source.request_xml()

        mock_create.assert_called_once_with(uri=source.url)

    def test_create_or_update_passes_timeout_to_add_pid_provider(self):
        source = MagicMock()
        source.update.return_value = False
        source.add_pid_provider.return_value = False
        with patch.object(ArticleSource, "get", return_value=source):
            ArticleSource.create_or_update(
                user=MagicMock(), url="https://x/y.xml", timeout=7
            )

        source.add_pid_provider.assert_called_once()
        self.assertEqual(source.add_pid_provider.call_args.kwargs["timeout"], 7)


class ArticleCheckAvailabilityTimeoutTest(unittest.TestCase):
    def test_timeout_is_passed_to_article_availability(self):
        article = Article(pid_v3="timeout-v3")
        urls_data = [
            {
                "collection": MagicMock(),
                "url": "https://www.scielo.br/j/abc/a/x/?format=html",
                "format": "html",
                "lang": None,
            }
        ]
        availability = MagicMock()
        availability.all.return_value = []
        with patch.object(
            Article, "urls_data", new_callable=PropertyMock, return_value=urls_data
        ), patch.object(Article, "is_pp_xml_valid", return_value=True), \
             patch.object(Article, "mark_as_available"), \
             patch.object(
                 Article, "article_availability", new_callable=PropertyMock,
                 return_value=availability,
             ), \
             patch.object(ArticleAvailability, "create_or_update") as mock_create_or_update:
            article.check_availability(MagicMock(), force_update=True, timeout=7)

        self.assertEqual(mock_create_or_update.call_args.kwargs["timeout"], 7)
