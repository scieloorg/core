"""
Relatório de itens indisponíveis: filtro de acrônimo por coleção do par e
totais de pares selecionados, verificados, ignorados e com falha.
"""

import shutil
import tempfile
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone

from article.models import Article, ArticleAvailability
from article.report import unavailable_items
from collection.models import Collection
from journal.models import Journal, SciELOJournal
from report.models import ReportCSV

User = get_user_model()

MEDIA_ROOT = tempfile.mkdtemp()


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class UnavailableItemsTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(username="unavailable-items", password="x")
        cls.scl = Collection.objects.create(
            acron3="scl", domain="www.scielo.br", is_active=True, creator=cls.user
        )
        cls.psi = Collection.objects.create(
            acron3="psi", domain="pepsic.bvsalud.org", is_active=True, creator=cls.user
        )
        cls.journal = Journal.objects.create(creator=cls.user, title="Journal")
        SciELOJournal.objects.create(
            issn_scielo="0000-0001",
            collection=cls.scl,
            journal=cls.journal,
            journal_acron="foo",
            creator=cls.user,
        )
        SciELOJournal.objects.create(
            issn_scielo="0000-0002",
            collection=cls.psi,
            journal=cls.journal,
            journal_acron="bar",
            creator=cls.user,
        )
        cls.article = Article.objects.create(
            pid_v3="UnavailV3pid001", journal=cls.journal, creator=cls.user
        )

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_ROOT, ignore_errors=True)

    def add(self, collection, url, days_ago=40, error="NonRetryableError"):
        obj = ArticleAvailability.objects.create(
            article=self.article,
            collection=collection,
            url=url,
            fmt="html",
            available=False,
            error=error,
            creator=self.user,
        )
        ArticleAvailability.objects.filter(pk=obj.pk).update(
            updated=timezone.now() - timedelta(days=days_ago)
        )

    def test_journal_acron_must_match_the_pair_collection(self):
        self.add(self.scl, "https://scl/a1")
        self.add(self.psi, "https://psi/a1")
        select = unavailable_items.select_outdated_availability

        self.assertEqual(
            [], select(30, collection_acron_list=["psi"], journal_acron_list=["foo"])
        )
        self.assertEqual(
            [(self.article.id, self.psi.id)],
            select(30, collection_acron_list=["psi"], journal_acron_list=["bar"]),
        )
        self.assertEqual(
            [(self.article.id, self.scl.id)], select(30, journal_acron_list=["foo"])
        )

    def test_recheck_classifies_checked_skipped_and_failed(self):
        pairs = [(self.article.id, self.scl.id), (self.article.id, self.psi.id)]

        with patch.object(Article, "is_pp_xml_valid", return_value=None):
            result = unavailable_items.recheck_availability(self.user, pairs)
        self.assertEqual({"checked": [], "skipped": pairs, "failed": []}, result)

        with patch.object(Article, "is_pp_xml_valid", return_value=1), patch.object(
            Article, "check_availability", side_effect=[False, None]
        ):
            result = unavailable_items.recheck_availability(self.user, pairs)
        self.assertEqual(
            {"checked": [pairs[0]], "skipped": [], "failed": [pairs[1]]}, result
        )

    def test_report_lists_only_pairs_checked_in_this_run(self):
        self.add(self.scl, "https://scl/a1-404")
        self.add(self.psi, "https://psi/a1-404")
        rechecked = {
            "checked": [(self.article.id, self.psi.id)],
            "skipped": [(self.article.id, self.scl.id)],
            "failed": [],
        }

        with patch(
            "article.report.unavailable_items.recheck_availability",
            return_value=rechecked,
        ):
            first = unavailable_items.generate_report(self.user, days=30)
            second = unavailable_items.generate_report(self.user, days=30)

        self.assertEqual(
            {"selected": 2, "checked": 1, "skipped": 1, "failed": 0, "unavailable": 1},
            {k: v for k, v in first.items() if k != "report_id"},
        )
        report = ReportCSV.objects.get(id=first["report_id"])
        with report.file.open("rb") as f:
            content = f.read().decode("utf-8")
        self.assertIn("https://psi/a1-404", content)
        self.assertNotIn("https://scl/a1-404", content)
        self.assertEqual(1, report.columns["checked"])
        self.assertEqual(1, report.columns["skipped"])
        # cada execução gera o seu próprio relatório
        self.assertNotEqual(first["report_id"], second["report_id"])
