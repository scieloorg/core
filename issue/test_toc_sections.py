from django.test import TestCase

from core.models import Language
from core.users.models import User
from issue.articlemeta.issue_utils import fix_section_data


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
