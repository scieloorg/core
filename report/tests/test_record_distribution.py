import csv
from io import StringIO

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse
from django.utils import translation

from article import choices as article_choices
from article.models import Article, ArticleSource
from collection.models import Collection
from journal.models import Journal, SciELOJournal
from pid_provider import choices as pid_provider_choices
from pid_provider.models import PidProviderXML
from report import record_distribution
from report.forms import RecordDistributionFilterForm
from report.record_views import RECORD_REPORT_VIEWS, RecordComparisonView

User = get_user_model()

DONE = pid_provider_choices.PPXML_STATUS_DONE
TODO = pid_provider_choices.PPXML_STATUS_TODO


def rows_by_key(report):
    return {(row["collection"], row["year"]): row for row in report["rows"]}


def counts(row):
    """{status: n} das células não vazias."""
    return {cell["status"]: cell["count"] for cell in row["cells"] if cell["count"]}


def totals(row):
    return [cell["count"] for cell in row["cells"]]


class RecordDataMixin:
    """
    PidProviderXML:
        both:    fascículo 2023, online 2022, coleções scl e arg, DONE
        scl:     fascículo 2023, sem ano online, coleção scl, TODO
        no_year: sem ano, sem coleção, sem status
    ArticleSource:
        both (scl, completed), both (arg, error), sem PidProviderXML (scl, pending)
    Article:
        both (periódico nas coleções scl e arg, ano 2022, PUBLIC)
    """

    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(username="records-user", password="x")
        cls.superuser = User.objects.create_superuser(
            username="records-admin", email="admin@example.org", password="x"
        )
        cls.scl = Collection.objects.create(acron3="scl", creator=cls.user)
        cls.arg = Collection.objects.create(acron3="arg", creator=cls.user)
        cls.journal = Journal.objects.create(title="Journal", creator=cls.user)
        for collection in (cls.scl, cls.arg):
            SciELOJournal.objects.create(
                journal=cls.journal,
                collection=collection,
                journal_acron="j",
                creator=cls.user,
            )
        cls.both = PidProviderXML.objects.create(
            pub_year="2023",
            article_pub_year="2022",
            proc_status=DONE,
            creator=cls.user,
        )
        cls.both.collections.add(cls.scl, cls.arg)
        cls.only_scl = PidProviderXML.objects.create(
            pub_year="2023", article_pub_year="", proc_status=TODO, creator=cls.user
        )
        cls.only_scl.collections.add(cls.scl)
        cls.no_year = PidProviderXML.objects.create(proc_status=None, creator=cls.user)

        for collection, pp_xml, status in (
            (cls.scl, cls.both, ArticleSource.StatusChoices.COMPLETED),
            (cls.arg, cls.both, ArticleSource.StatusChoices.ERROR),
            (cls.scl, None, ArticleSource.StatusChoices.PENDING),
        ):
            ArticleSource.objects.create(
                collection=collection,
                pid_provider_xml=pp_xml,
                status=status,
                creator=cls.user,
            )
        Article.objects.create(
            pid_v3="records-v3",
            pp_xml=cls.both,
            journal=cls.journal,
            pub_date_year="2022",
            data_status=article_choices.DATA_STATUS_PUBLIC,
            creator=cls.user,
        )


class BuildDistributionTest(RecordDataMixin, TestCase):
    def test_year_is_online_year_or_issue_year(self):
        report = record_distribution.build_distribution(
            record_distribution.PID_PROVIDER_XML
        )
        rows = rows_by_key(report)
        self.assertEqual(
            [(None, "2023"), (None, "2022"), (None, None)],
            [(row["collection"], row["year"]) for row in report["rows"]],
        )
        self.assertEqual({TODO: 1}, counts(rows[None, "2023"]))
        self.assertEqual({DONE: 1}, counts(rows[None, "2022"]))

    def test_record_without_status_has_its_own_column(self):
        report = record_distribution.build_distribution(
            record_distribution.PID_PROVIDER_XML
        )
        self.assertIsNone(report["columns"][-1][0])
        self.assertEqual({DONE: 1, TODO: 1, None: 1}, counts(report["totals"]))
        self.assertEqual(3, report["totals"]["total"])

    def test_columns_follow_choices(self):
        report = record_distribution.build_distribution(record_distribution.ARTICLE)
        self.assertEqual(list(article_choices.DATA_STATUS), report["columns"])

    def test_record_in_two_collections_counts_once_in_total(self):
        for source, expected_total in (
            (record_distribution.PID_PROVIDER_XML, 3),
            (record_distribution.ARTICLE, 1),
        ):
            with self.subTest(source.slug):
                report = record_distribution.build_distribution(
                    source, group_by=record_distribution.GROUP_BY_COLLECTION
                )
                rows = rows_by_key(report)
                self.assertEqual(1, rows["arg", None]["total"])
                self.assertEqual(expected_total, report["totals"]["total"])

    def test_record_without_collection_goes_last(self):
        report = record_distribution.build_distribution(
            record_distribution.PID_PROVIDER_XML,
            group_by=record_distribution.GROUP_BY_COLLECTION,
        )
        self.assertEqual(
            ["arg", "scl", None], [row["collection"] for row in report["rows"]]
        )

    def test_group_by_collection_and_year(self):
        report = record_distribution.build_distribution(
            record_distribution.PID_PROVIDER_XML,
            group_by=record_distribution.GROUP_BY_COLLECTION_AND_YEAR,
        )
        self.assertEqual(
            [("arg", "2022"), ("scl", "2023"), ("scl", "2022"), (None, None)],
            [(row["collection"], row["year"]) for row in report["rows"]],
        )

    def test_collection_filter_shows_only_that_collection(self):
        for source, expected_total in (
            (record_distribution.PID_PROVIDER_XML, 2),
            (record_distribution.ARTICLE_SOURCE, 2),
            (record_distribution.ARTICLE, 1),
        ):
            with self.subTest(source.slug):
                report = record_distribution.build_distribution(
                    source,
                    group_by=record_distribution.GROUP_BY_COLLECTION,
                    collection=self.scl,
                )
                self.assertEqual(["scl"], [row["collection"] for row in report["rows"]])
                self.assertEqual(expected_total, report["totals"]["total"])

    def test_year_range(self):
        report = record_distribution.build_distribution(
            record_distribution.PID_PROVIDER_XML, year_from="2022", year_to="2022"
        )
        self.assertEqual({DONE: 1}, counts(report["totals"]))

    def test_article_source_year_comes_from_pid_provider_xml(self):
        report = record_distribution.build_distribution(
            record_distribution.ARTICLE_SOURCE
        )
        rows = rows_by_key(report)
        self.assertEqual({"completed": 1, "error": 1}, counts(rows[None, "2022"]))
        self.assertEqual({"pending": 1}, counts(rows[None, None]))

    def test_percent(self):
        report = record_distribution.build_distribution(
            record_distribution.ARTICLE_SOURCE, year_from="2022"
        )
        percents = {c["status"]: c["percent"] for c in report["totals"]["cells"]}
        self.assertEqual(50, percents["completed"])

    def test_number_of_queries(self):
        for group_by, expected in (
            (record_distribution.GROUP_BY_YEAR, 1),
            # uma a mais: total sem repetir registros de mais de uma coleção
            (record_distribution.GROUP_BY_COLLECTION, 2),
        ):
            with self.subTest(group_by), self.assertNumQueries(expected):
                record_distribution.build_distribution(
                    record_distribution.PID_PROVIDER_XML, group_by=group_by
                )


class BuildComparisonTest(RecordDataMixin, TestCase):
    """Colunas: PidProviderXML, ArticleSource, Article."""

    def test_pairs_totals_by_year(self):
        report = record_distribution.build_comparison()
        rows = rows_by_key(report)
        self.assertEqual([1, 0, 0], totals(rows[None, "2023"]))
        self.assertEqual([1, 2, 1], totals(rows[None, "2022"]))
        self.assertEqual([1, 1, 0], totals(rows[None, None]))
        self.assertEqual([3, 3, 1], totals(report["totals"]))

    def test_difference_from_pid_provider_xml(self):
        report = record_distribution.build_comparison()
        self.assertEqual(
            [None, 0, -2], [cell["difference"] for cell in report["totals"]["cells"]]
        )

    def test_totals_match_distribution_reports(self):
        comparison = record_distribution.build_comparison(collection=self.scl)
        self.assertEqual(
            [
                record_distribution.build_distribution(source, collection=self.scl)[
                    "totals"
                ]["total"]
                for source in record_distribution.COMPARED_SOURCES
            ],
            totals(comparison["totals"]),
        )


class RecordDistributionFilterFormTest(TestCase):
    def test_groups_by_year_by_default(self):
        form = RecordDistributionFilterForm({})
        self.assertTrue(form.is_valid())
        self.assertEqual(
            record_distribution.GROUP_BY_YEAR, form.cleaned_data["group_by"]
        )

    def test_invalid_years(self):
        for data, field in (
            ({"year_from": "20x4"}, "year_from"),
            ({"year_from": "2024", "year_to": "2020"}, "year_to"),
        ):
            with self.subTest(data):
                self.assertIn(field, RecordDistributionFilterForm(data).errors)


class RecordReportViewsTest(RecordDataMixin, TestCase):
    def login_with_permissions(self, *codenames):
        self.user.user_permissions.set(
            Permission.objects.filter(codename__in=("access_admin", *codenames))
        )
        self.client.force_login(self.user)

    def test_pages_for_every_grouping(self):
        self.client.force_login(self.superuser)
        for view in RECORD_REPORT_VIEWS:
            for group_by, _label in record_distribution.GROUP_BY_OPTIONS:
                with self.subTest(view=view.slug, group_by=group_by):
                    response = self.client.get(
                        reverse(view.url_name), {"group_by": group_by}
                    )
                    self.assertEqual(200, response.status_code)
                    self.assertContains(response, 'class="total"')

    def test_anonymous_is_sent_to_login(self):
        for view in RECORD_REPORT_VIEWS:
            with self.subTest(view.slug):
                response = self.client.get(reverse(view.url_name))
                self.assertEqual(302, response.status_code)
                self.assertIn("login", response.url)

    def test_requires_permission_on_the_model(self):
        self.login_with_permissions("view_article")
        expected = {
            "report_article_distribution": True,
            "report_article_source_distribution": False,
            "report_pid_provider_xml_distribution": False,
            "report_record_comparison": False,
        }
        for url_name, allowed in expected.items():
            with self.subTest(url_name):
                response = self.client.get(reverse(url_name))
                # sem permissão, o Wagtail volta à página inicial do admin
                self.assertEqual(200 if allowed else 302, response.status_code)

    def test_comparison_requires_permission_on_all_models(self):
        self.login_with_permissions(
            "view_article", "view_articlesource", "view_pidproviderxml"
        )
        response = self.client.get(reverse(RecordComparisonView.url_name))
        self.assertEqual(200, response.status_code)

    def test_reports_menu_shows_only_allowed_reports(self):
        self.login_with_permissions("view_article")
        response = self.client.get(reverse("wagtailadmin_home"))
        self.assertContains(response, reverse("report_article_distribution"))
        self.assertNotContains(response, reverse("report_record_comparison"))

    def test_invalid_filter_shows_error_instead_of_report(self):
        self.client.force_login(self.superuser)
        response = self.client.get(
            reverse("report_article_distribution"),
            {"year_from": "abc", "format": "csv"},
        )
        self.assertIsNone(response.context["report"])
        self.assertContains(response, "error-message")

    def test_empty_result(self):
        self.client.force_login(self.superuser)
        response = self.client.get(
            reverse("report_article_distribution"), {"year_from": "2099"}
        )
        self.assertEqual([], response.context["report"]["rows"])
        self.assertNotContains(response, "format=csv")

    def test_distribution_csv(self):
        self.client.force_login(self.superuser)
        response = self.client.get(
            reverse("report_pid_provider_xml_distribution"), {"format": "csv"}
        )
        header, *rows = csv.reader(StringIO(response.content.decode()), delimiter=";")
        self.assertEqual(["collection", "year", TODO, f"{TODO} (%)"], header[:4])
        self.assertEqual(["not-informed", "not-informed (%)", "total"], header[-3:])
        self.assertEqual(["", "2023", "1", "100.0"], rows[0][:4])
        self.assertEqual(("total", "3"), (rows[-1][0], rows[-1][-1]))

    def test_comparison_csv(self):
        self.client.force_login(self.superuser)
        response = self.client.get(
            reverse("report_record_comparison"), {"format": "csv", "year_to": "2022"}
        )
        self.assertEqual(
            [
                [
                    "collection",
                    "year",
                    "pid_provider_xml",
                    "article_source",
                    "article_source (difference)",
                    "article",
                    "article (difference)",
                ],
                ["", "2022", "1", "2", "1", "1", "0"],
                ["total", "", "1", "2", "1", "1", "0"],
            ],
            list(csv.reader(StringIO(response.content.decode()), delimiter=";")),
        )

    def test_titles_are_translated(self):
        expected = {
            "pt-br": "Comparação dos totais de registros",
            "es": "Comparación de los totales de registros",
            "en": "Comparison of record totals",
        }
        for language, title in expected.items():
            with self.subTest(language), translation.override(language):
                self.assertEqual(title, str(RecordComparisonView.title))
