from django.test import TestCase

from core.models import Language
from core.users.models import User
from issue.articlemeta.issue_utils import fix_section_data
from issue.articlemeta.loader import load_issue_sections
from issue.models import AMIssue, Issue
from journal.models import Journal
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

    def test_text_without_letters_is_skipped_without_error(self):
        result = list(
            fix_section_data(
                [
                    {"c": "A00", "l": "xx", "t": "-"},
                    {"c": "A01", "l": "pt", "t": "Artigos"},
                ]
            )
        )
        self.assertEqual([{"c": "A01", "l": self.pt, "t": "Artigos"}], result)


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
