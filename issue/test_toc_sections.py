from unittest.mock import patch

from django.test import TestCase
from lxml import etree
from rest_framework.request import Request
from rest_framework.test import APIRequestFactory

from article.api.v1.serializers import ArticleSerializer
from article.models import Article
from article.sources.xmlsps import get_or_create_toc_sections
from collection.models import Collection
from core.models import Language
from core.users.models import User
from issue.articlemeta.issue_utils import fix_section_data
from issue.articlemeta.loader import get_issue_data_from_am_issue, load_issue_sections
from issue.formats.articlemeta_format import ArticlemetaIssueFormatter
from issue.models import AMIssue, Issue, TableOfContents
from issue.tasks import task_update_issues_from_amissue
from journal.models import Journal, SciELOJournal
from tracker.models import UnexpectedEvent


class FixSectionDataTest(TestCase):
    def setUp(self):
        self.user = User.objects.create(username="teste", password="teste")
        self.pt = Language.objects.create(creator=self.user, code2="pt")
        self.en = Language.objects.create(creator=self.user, code2="en")

    def test_strips_text(self):
        result = list(fix_section_data([{"c": "A01", "l": "pt", "t": " Artigos "}]))
        self.assertEqual([{"c": "A01", "l": self.pt, "t": "Artigos"}], result)

    def test_without_language_splits_text_by_language(self):
        result = list(
            fix_section_data(
                [{"c": "A01", "t": "Artigos de revisão / Original articles"}]
            )
        )
        self.assertEqual(
            [
                {"c": "A01", "l": self.pt, "t": "Artigos de revisão"},
                {"c": "A01", "l": self.en, "t": "Original articles"},
            ],
            result,
        )

    def test_unknown_language_splits_text_by_language(self):
        result = list(
            fix_section_data([{"c": "A01", "l": "xx", "t": "Original articles"}])
        )
        self.assertEqual([{"c": "A01", "l": self.en, "t": "Original articles"}], result)

    def test_invalid_sections_are_kept_without_text_or_language(self):
        result = list(
            fix_section_data(
                [
                    {"c": "A00", "l": "xx", "t": "-"},
                    {"c": "A01", "l": "pt", "t": " "},
                    {"c": "A02", "l": "pt", "t": "Artigos"},
                ]
            )
        )
        self.assertEqual(
            [
                {"c": "A00", "l": None, "t": "-"},
                {"c": "A01", "l": None, "t": None},
                {"c": "A02", "l": self.pt, "t": "Artigos"},
            ],
            result,
        )

    def test_journal_languages_ambiguous_text_is_repeated_for_each_language(self):
        es = Language.objects.create(creator=self.user, code2="es")
        result = list(
            fix_section_data(
                [{"c": "A01", "t": "Editorial"}], [self.pt, es, self.en]
            )
        )
        self.assertEqual(
            [
                {"c": "A01", "l": self.pt, "t": "Editorial"},
                {"c": "A01", "l": es, "t": "Editorial"},
                {"c": "A01", "l": self.en, "t": "Editorial"},
            ],
            result,
        )

    def test_journal_languages_detected_language_of_the_journal(self):
        result = list(
            fix_section_data(
                [{"c": "A01", "t": "Artigos de revisão"}], [self.pt, self.en]
            )
        )
        self.assertEqual([{"c": "A01", "l": self.pt, "t": "Artigos de revisão"}], result)

    def test_journal_languages_do_not_change_section_with_language(self):
        result = list(
            fix_section_data([{"c": "A01", "l": "pt", "t": "Editorial"}], [self.en])
        )
        self.assertEqual([{"c": "A01", "l": self.pt, "t": "Editorial"}], result)


class LoadIssueSectionsTest(TestCase):
    def setUp(self):
        self.user = User.objects.create(username="teste", password="teste")
        self.journal = Journal.objects.create(creator=self.user, title="Journal")
        self.issue = Issue.create(
            user=self.user, journal=self.journal, number="2", volume="52",
            season=None, year="2018", month=None, supplement=None,
        )

    def test_registers_event_when_v49_has_no_valid_section(self):
        am_issue = AMIssue(
            pid="0034-891020180002",
            data={"issue": {"v49": [{"c": "A00", "l": "pt", "t": " "}]}},
        )
        result = load_issue_sections(
            self.user, self.issue, am_issue, issue_data={"sections_data": []}
        )
        self.assertFalse(result)
        self.assertTrue(
            UnexpectedEvent.objects.filter(
                action="issue.articlemeta.loader.load_issue_sections"
            ).exists()
        )

    def test_without_v49_does_nothing(self):
        am_issue = AMIssue(pid="0034-891020180002", data={"issue": {}})
        result = load_issue_sections(
            self.user, self.issue, am_issue, issue_data={"sections_data": []}
        )
        self.assertTrue(result)
        self.assertFalse(UnexpectedEvent.objects.exists())


class SectionsTestMixin:
    def setUp(self):
        self.user = User.objects.create(username="teste", password="teste")
        self.pt = Language.objects.create(creator=self.user, code2="pt")
        self.journal = Journal.objects.create(creator=self.user, title="Journal")
        self.collection = Collection.objects.create(creator=self.user, acron3="scl")
        self.issue = Issue.create(
            user=self.user, journal=self.journal, number="2", volume="52",
            season=None, year="2018", month=None, supplement=None,
        )

    def sections(self, *texts):
        return [{"c": f"C{i}", "l": self.pt, "t": text} for i, text in enumerate(texts)]

    def texts(self):
        return [
            toc.journal_toc.text
            for toc in self.issue.table_of_contents.order_by("sort_order")
        ]


class IssueAddSectionsTest(SectionsTestMixin, TestCase):
    def test_keeps_v49_order(self):
        self.issue.add_sections(self.user, self.sections("B", "A", "C"), self.collection)
        self.assertEqual(["B", "A", "C"], self.texts())
        self.assertEqual(
            [0, 1, 2],
            list(self.issue.table_of_contents.values_list("sort_order", flat=True)),
        )

    def test_removes_sections_no_longer_in_v49(self):
        self.issue.add_sections(self.user, self.sections("A", "B"), self.collection)
        self.issue.add_sections(self.user, self.sections("A", "B2"), self.collection)
        self.assertEqual(["A", "B2"], self.texts())

    def test_keeps_sections_of_other_collections_and_linked_to_articles(self):
        other = Collection.objects.create(creator=self.user, acron3="arg")
        self.issue.add_sections(self.user, self.sections("X"), other)
        self.issue.add_sections(self.user, self.sections("A", "B"), self.collection)
        article = Article.objects.create(
            creator=self.user, journal=self.journal, issue=self.issue
        )
        article.sections.set(self.issue.table_of_contents.filter(journal_toc__text="B"))

        self.issue.add_sections(self.user, self.sections("A"), self.collection)

        self.assertEqual({"X", "A", "B"}, set(self.texts()))

    def test_section_without_text_raises_and_removes_nothing(self):
        self.issue.add_sections(self.user, self.sections("A", "B"), self.collection)
        sections = self.sections("A", "C") + [{"c": "C9", "l": self.pt, "t": None}]
        with self.assertRaises(ValueError):
            self.issue.add_sections(self.user, sections, self.collection)
        self.assertEqual({"A", "B", "C"}, set(self.texts()))

    def test_error_is_registered_by_loader_and_keeps_sections(self):
        self.issue.add_sections(self.user, self.sections("A"), self.collection)
        with patch.object(
            TableOfContents, "create_or_update", side_effect=ValueError("invalid")
        ):
            result = load_issue_sections(
                self.user,
                self.issue,
                sections_data=self.sections("B"),
                collection=self.collection,
            )
        self.assertFalse(result)
        self.assertEqual(["A"], self.texts())
        self.assertTrue(
            UnexpectedEvent.objects.filter(
                action="issue.articlemeta.loader.load_issue_sections"
            ).exists()
        )

    def test_export_only_sections_of_the_collection(self):
        other = Collection.objects.create(creator=self.user, acron3="arg")
        SciELOJournal.objects.create(
            journal=self.journal, collection=self.collection, issn_scielo="0034-8910"
        )
        self.issue.add_sections(self.user, self.sections("X"), other)
        self.issue.add_sections(self.user, self.sections("A", "B"), self.collection)

        formatter = object.__new__(ArticlemetaIssueFormatter)
        formatter.obj = self.issue
        formatter.journal = self.journal
        formatter.collection_acron = "scl"
        formatter._scielo_journal = None
        formatter.result = {"issue": {}}
        formatter._format_code_sections()

        self.assertEqual(
            ["A", "B"], [item["t"] for item in formatter.result["issue"]["v49"]]
        )


class GetItemsByTitleTest(SectionsTestMixin, TestCase):
    def test_finds_parts_of_v49_title_split_by_language(self):
        en = Language.objects.create(creator=self.user, code2="en")
        AMIssue.objects.create(
            creator=self.user, pid="scl-", collection=self.collection,
            new_record=self.issue,
            data={"issue": {"v49": [
                {"c": "C1", "t": "Comunicação Breve / Brief Communication"},
            ]}},
        )
        self.issue.add_sections(
            self.user,
            [
                {"c": "C1", "l": self.pt, "t": "Comunicação Breve"},
                {"c": "C1", "l": en, "t": "Brief Communication"},
                {"c": "C2", "l": self.pt, "t": "Comunicação Breve"},
            ],
            self.collection,
        )

        items = TableOfContents.get_items_by_title(
            self.issue, "Comunicação Breve / Brief Communication"
        )

        self.assertEqual(
            [("C1", "Comunicação Breve"), ("C1", "Brief Communication")],
            [(item.journal_toc.code, item.journal_toc.text) for item in items],
        )


class GetOrCreateTocSectionsTest(SectionsTestMixin, TestCase):
    def add_am_issue(self, acron3, data):
        return AMIssue.objects.create(
            creator=self.user,
            pid=f"{acron3}-",
            collection=Collection.objects.create(creator=self.user, acron3=acron3),
            new_record=self.issue,
            data=data,
        )

    def test_loads_sections_of_collections_without_sections(self):
        self.issue.add_sections(self.user, self.sections("A"), self.collection)
        AMIssue.objects.create(
            creator=self.user, pid="scl-", collection=self.collection,
            new_record=self.issue, data={"issue": {"v49": []}},
        )
        with_v49 = self.add_am_issue("arg", {"issue": {"v49": []}})
        without_data = self.add_am_issue("chl", None)
        self.add_am_issue("col", {"issue": {}})

        with patch("article.sources.xmlsps.load_issue_sections") as mock_load:
            get_or_create_toc_sections(
                etree.fromstring("<article/>"), self.user, [], self.issue
            )

        self.assertEqual(
            {with_v49, without_data},
            {call.kwargs["am_issue"] for call in mock_load.call_args_list},
        )


class ArticleSerializerTocSectionsTest(SectionsTestMixin, TestCase):
    def test_toc_sections(self):
        self.issue.add_sections(self.user, self.sections("A", "B"), self.collection)
        article = Article.objects.create(
            creator=self.user, journal=self.journal, issue=self.issue
        )
        article.sections.set(self.issue.table_of_contents.filter(journal_toc__text="B"))

        request = Request(APIRequestFactory().get("/"))
        data = ArticleSerializer(article, context={"request": request}).data

        self.assertEqual(["B"], [item["text"] for item in data["toc_sections"]])


class TaskUpdateIssuesFromAMIssueSectionsTest(SectionsTestMixin, TestCase):
    def test_loads_missing_sections_of_existing_issue(self):
        SciELOJournal.objects.create(
            journal=self.journal, collection=self.collection, issn_scielo="0034-8910"
        )
        AMIssue.objects.create(
            creator=self.user,
            pid="0034-891020180002",
            collection=self.collection,
            new_record=self.issue,
            data={
                "issue": {
                    "v65": [{"_": "20180000"}],
                    "v49": [{"c": "A01", "l": "pt", "t": "Artigos"}],
                }
            },
        )

        task_update_issues_from_amissue.run(user_id=self.user.id, collection_acron="scl")

        self.assertEqual(["Artigos"], self.texts())


class GetIssueDataFromAMIssueSectionsTest(SectionsTestMixin, TestCase):
    def test_uses_journal_text_languages(self):
        en = Language.objects.create(creator=self.user, code2="en")
        self.journal.text_language.set([self.pt, en])
        SciELOJournal.objects.create(
            journal=self.journal, collection=self.collection, issn_scielo="0034-8910"
        )
        am_issue = AMIssue(
            pid="0034-891020180002",
            collection=self.collection,
            data={
                "issue": {
                    "v65": [{"_": "20180000"}],
                    "v49": [{"c": "A01", "t": "Editorial"}],
                }
            },
        )

        data = get_issue_data_from_am_issue(am_issue)

        self.assertEqual(
            {("pt", "Editorial"), ("en", "Editorial")},
            {(item["l"].code2, item["t"]) for item in data["sections_data"]},
        )
