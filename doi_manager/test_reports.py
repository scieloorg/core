"""
Resultados do depósito de DOI: resultado de cada DOI, custos por mês e
exportação no formato ID (doi_manager.reports)
"""
from datetime import date, datetime, timezone
from decimal import Decimal

from django.conf import settings
from django.contrib.auth.models import Group, Permission
from django.test import TestCase
from django.urls import reverse

from article.models import Article
from collection.models import Collection
from core.users.models import User
from doi_manager import choices
from doi_manager.models import (
    CrossRefConfiguration,
    DOIDeposit,
    DOIDepositItem,
    DOIDepositor,
    DOIRegistrationFee,
    JournalDOIPrefix,
)
from doi_manager.reports import export_id_lines
from journal.models import Journal, SciELOJournal

SUCCESS = choices.ITEM_STATUS_SUCCESS
FAILURE = choices.ITEM_STATUS_FAILURE


def dt(year, month, day):
    return datetime(year, month, day, 12, tzinfo=timezone.utc)


class ReportTestMixin:
    def setUp(self):
        self.admin = User.objects.create_superuser(
            username="admin", email="admin@example.org", password="admin"
        )
        self.scl = Collection.objects.create(acron3="scl", is_active=True)
        self.arg = Collection.objects.create(acron3="arg", is_active=True)
        self.journal_scl = self.add_journal("Journal SCL", self.scl, "0001-0001")
        self.journal_arg = self.add_journal("Journal ARG", self.arg, "0002-0002")
        self.depositor = DOIDepositor.objects.create(name="Depositor SCL")
        self.prefix = CrossRefConfiguration.objects.create(
            prefix="10.1590", depositor=self.depositor
        )
        JournalDOIPrefix.objects.create(journal=self.journal_scl, crossref_configuration=self.prefix)
        self.other_depositor = DOIDepositor.objects.create(name="Depositor ARG")
        self.other_prefix = CrossRefConfiguration.objects.create(
            prefix="10.4321", depositor=self.other_depositor
        )
        JournalDOIPrefix.objects.create(
            journal=self.journal_arg, crossref_configuration=self.other_prefix
        )
        DOIRegistrationFee.objects.create(
            start_date=date(2020, 1, 1), current_fee=Decimal("1"), backfile_fee=Decimal("0.15")
        )

        self.article = Article.objects.create(
            journal=self.journal_scl, pid_v2="S0001-00012024000100001", pub_date_year="2024"
        )
        self.a = self.item(dt(2024, 2, 10), "10.1590/a", 2024, SUCCESS, article=self.article,
                           citations=[[1, "10.1000/r1"], [12, "10.1000/r12"]])
        self.item(dt(2024, 2, 11), "10.1590/b", 2010, SUCCESS)
        self.item(dt(2024, 2, 12), "10.1590/c", 2024, FAILURE)
        # atualização de a (mesmo artigo): o mais recente vale na exportação
        self.item(dt(2024, 3, 1), "10.1590/A", 2024, SUCCESS, article=self.article)
        self.arg_item = self.item(
            dt(2024, 2, 10), "10.4321/x", 2024, SUCCESS, prefix=self.other_prefix
        )

    def add_journal(self, title, collection, issn):
        journal = Journal.objects.create(title=title)
        SciELOJournal.objects.create(journal=journal, collection=collection, issn_scielo=issn)
        return journal

    def item(self, deposit_date, doi, year, status, prefix=None, article=None, citations=None):
        prefix = prefix or self.prefix
        deposit = DOIDeposit.objects.create(
            crossref_configuration=prefix, deposit_date=deposit_date
        )
        return DOIDepositItem.objects.create(
            deposit=deposit,
            doi=doi,
            publication_year=year,
            status=status,
            article=article,
            journal=self.journal_scl if prefix == self.prefix else self.journal_arg,
            resolved_citations=citations,
        )

    def team_user(self):
        group, _ = Group.objects.get_or_create(name=settings.COLLECTION_TEAM)
        group.permissions.add(
            Permission.objects.get(codename="access_admin"),
            *Permission.objects.filter(content_type__app_label="doi_manager"),
        )
        user = User.objects.create_user(username="scl_team", password="x")
        user.groups.add(group)
        user.collection.add(self.scl)
        return user


class DOIRegistrationResultsReportTest(ReportTestMixin, TestCase):
    url = reverse("doi_manager_reports:results")

    def listed(self, **params):
        response = self.client.get(self.url, params)
        self.assertEqual(200, response.status_code)
        return [item.doi for item in response.context["object_list"]]

    def test_superuser_lists_all(self):
        self.client.force_login(self.admin)

        self.assertEqual(5, len(self.listed()))
        self.assertEqual(["10.1590/c"], self.listed(status=FAILURE))
        self.assertEqual(
            ["10.1590/A", "10.1590/a"], self.listed(doi_or_pid="S0001-00012024000100001")
        )
        self.assertEqual(["10.4321/x"], self.listed(collection=self.arg.pk))

    def test_scope_of_collection_team(self):
        self.client.force_login(self.team_user())

        self.assertNotIn("10.4321/x", self.listed())
        self.assertEqual(4, len(self.listed()))

    def test_export_csv_and_id_link(self):
        self.client.force_login(self.admin)

        response = self.client.get(self.url, {"export": "csv"})
        self.assertEqual(200, response.status_code)
        self.assertIn(b"10.1590/b", b"".join(response.streaming_content))

        response = self.client.get(self.url, {"status": SUCCESS})
        self.assertContains(response, reverse("doi_manager_reports:export_id"))

    def test_user_without_permission(self):
        user = User.objects.create_user(username="no_perm", password="x")
        user.user_permissions.add(Permission.objects.get(codename="access_admin"))
        self.client.force_login(user)

        response = self.client.get(self.url)

        self.assertNotEqual(200, response.status_code)


class DOIExpensesReportTest(ReportTestMixin, TestCase):
    url = reverse("doi_manager_reports:expenses")

    def test_expenses_by_month_and_depositor(self):
        self.client.force_login(self.admin)

        response = self.client.get(self.url, {"depositor": self.depositor.pk})

        self.assertEqual(200, response.status_code)
        rows = list(response.context["object_list"])
        self.assertEqual(["2024-03", "2024-02"], [row["month"] for row in rows])
        march, february = rows
        self.assertEqual((0, 0, 1, Decimal("0")), (
            march["current"], march["backfile"], march["updates"], march["amount"]
        ))
        self.assertEqual((1, 1, 0, Decimal("1.15")), (
            february["current"], february["backfile"], february["updates"], february["amount"]
        ))
        self.assertEqual("USD", february["currency"])

    def test_scope_of_collection_team(self):
        self.client.force_login(self.team_user())

        response = self.client.get(self.url)

        self.assertEqual(
            {"Depositor SCL"}, {row["depositor"] for row in response.context["object_list"]}
        )

    def test_export(self):
        self.client.force_login(self.admin)

        response = self.client.get(self.url, {"export": "csv"})

        self.assertIn(b"2024-02", b"".join(response.streaming_content))


class ExportIdTest(ReportTestMixin, TestCase):
    def test_lines(self):
        lines = list(export_id_lines(DOIDepositItem.objects.filter(doi__istartswith="10.1590")))

        self.assertEqual(
            [
                "!ID 1",
                "!v880!S0001-00012024000100001",
                "!v001!10.1590/A",
                "!v237!10.1590/A",
                "!v003!art",
            ],
            lines[:5],
        )
        # a versão mais recente de 10.1590/a não tem referências; sem PID
        # v2, 10.1590/b não é exportado
        self.assertEqual(5, len(lines))

        self.a.doi = "10.1590/z"
        self.a.save()
        lines = list(export_id_lines(DOIDepositItem.objects.filter(doi="10.1590/z")))
        self.assertEqual(
            [
                "!ID 1",
                "!v880!S0001-00012024000100001",
                "!v001!10.1590/z",
                "!v237!10.1590/z",
                "!v003!art",
                "!ID 2",
                "!v880!S0001-0001202400010000100001",
                "!v001!10.1000/r1",
                "!v003!ref",
                "!v237!10.1000/r1",
                "!ID 3",
                "!v880!S0001-0001202400010000100012",
                "!v001!10.1000/r12",
                "!v003!ref",
                "!v237!10.1000/r12",
            ],
            lines,
        )

    def test_view_applies_filters_and_scope(self):
        self.client.force_login(self.team_user())
        url = reverse("doi_manager_reports:export_id")

        response = self.client.get(url, {"doi_or_pid": "10.4321/x"})
        self.assertEqual(200, response.status_code)
        self.assertEqual(b"", b"".join(response.streaming_content))

        response = self.client.get(url)
        content = b"".join(response.streaming_content)
        self.assertIn(b"!v880!S0001-00012024000100001\r\n", content)
        self.assertIn("doi.id", response["Content-Disposition"])
