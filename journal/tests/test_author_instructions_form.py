from importlib import import_module

from django.apps import apps

from config.settings.base import COLLECTION_TEAM
from core.models import Language
from editorialboard.tests_display import EditorialBoardBaseTest
from journal.choices import CLASSIC_WEBSITE_PAGE_FETCH_STATUS_OK
from journal.display import author_instructions_section
from journal.models import (
    AcceptedDocumentTypes,
    AuthorInstructionsHTML,
    DigitalAssets,
    SciELOJournal,
    SuppDocsRequiredForSubmission,
)
from journal.proxys import JournalProxyPanelInstructionsForAuthors


class AuthorInstructionsBaseTest(EditorialBoardBaseTest):
    def setUp(self):
        super().setUp()
        self.pt = Language.get_or_create(code2="pt", name="Portuguese")

    def add_html(self):
        return AuthorInstructionsHTML.objects.create(
            scielo_journal=self.in_scl,
            language="pt",
            status=CLASSIC_WEBSITE_PAGE_FETCH_STATUS_OK,
            source_url="https://classic.example.org/pinstruc.htm",
            extracted_html="<p onclick='x()'>Página clássica</p><script>x()</script>",
        )

    def add_topic(self, model=AcceptedDocumentTypes, text="Artigo original", **kwargs):
        kwargs.setdefault("language", self.pt)
        kwargs.setdefault("journal", self.journal)
        return model.objects.create(rich_text=f"<p>{text}</p>", **kwargs)


class AuthorInstructionsDisplayTest(AuthorInstructionsBaseTest):
    def shown(self):
        self.in_scl.refresh_from_db()
        context = author_instructions_section.get_context(self.in_scl, "pt-br")
        return bool(context["accepted_document_types"]), bool(
            context["instructions_html"]
        )

    def test_a_topic_does_not_replace_the_page_before_the_choice(self):
        self.add_html()
        self.add_topic()
        self.assertEqual((False, True), self.shown())

    def test_topics_replace_the_page_after_the_choice(self):
        self.add_html()
        self.add_topic()
        SciELOJournal.objects.update(show_structured_author_instructions=True)
        self.assertEqual((True, False), self.shown())

    def test_falls_back_when_the_choice_has_no_content(self):
        self.assertEqual((False, False), self.shown())
        topic = self.add_topic()
        self.assertEqual((True, False), self.shown())
        topic.delete()
        self.add_html()
        SciELOJournal.objects.update(show_structured_author_instructions=True)
        self.assertEqual((False, True), self.shown())

    def test_migration_keeps_what_is_shown(self):
        migration = import_module(
            "journal.migrations.0066_mantem_exibicao_das_instrucoes_aos_autores"
        )
        self.add_topic(SuppDocsRequiredForSubmission)
        self.add_topic(journal=self.other, language=None)
        migration.keep_current_display(apps, None)
        self.assertEqual(
            {self.journal.pk},
            set(
                SciELOJournal.objects.filter(
                    show_structured_author_instructions=True
                ).values_list("journal", flat=True)
            ),
        )


class AuthorInstructionsFormTest(AuthorInstructionsBaseTest):
    editable_topics = (
        "accepted_document_types",
        "authors_contributions",
        "digital_assets",
        "citations_and_references",
        "financing_statement",
        "additional_information",
    )

    def setUp(self):
        super().setUp()
        self.manager = self.create_user(COLLECTION_TEAM, collection=self.scl)
        self.client.force_login(self.manager)
        self.form_url = self.url(
            JournalProxyPanelInstructionsForAuthors, "edit", self.journal.pk
        )

    def post(self, structured, **data):
        formsets = {}
        for topic in self.editable_topics:
            formsets.update(
                {f"{topic}-TOTAL_FORMS": "0", f"{topic}-INITIAL_FORMS": "0"}
            )
        response = self.client.post(
            self.form_url,
            {
                **formsets,
                f"scielo_journal_{self.in_scl.pk}-structured": structured,
                **data,
            },
        )
        self.in_scl.refresh_from_db()
        return response

    def new_topic(self, language=True, text="Artigo original"):
        return {
            "accepted_document_types-TOTAL_FORMS": "1",
            "accepted_document_types-0-language": (
                '{"pk": %d}' % self.pt.pk if language else "null"
            ),
            "accepted_document_types-0-rich_text": '{"entityMap": {}, "blocks": [{"key": "a", "text": "%s", "type": "unstyled", "depth": 0, "inlineStyleRanges": [], "entityRanges": []}]}'
            % text,
            "accepted_document_types-0-ORDER": "1",
        }

    def test_tabs_in_order(self):
        self.add_html()
        self.add_topic()
        html = self.client.get(self.form_url).content.decode()
        positions = [
            html.index(f'id="tab-{name}"')
            for name in ("display", "topics", "classic_website")
        ]
        self.assertEqual(sorted(positions), positions)
        self.assertIn('sandbox=""', html)
        self.assertNotIn("onclick=&", html)
        self.assertNotIn(f"scielo_journal_{self.in_mex.pk}-", html)

    def test_topic_and_choice_in_the_same_submission(self):
        self.assertEqual(302, self.post("True", **self.new_topic()).status_code)
        self.assertTrue(self.in_scl.show_structured_author_instructions)
        self.assertEqual(self.manager, self.in_scl.updated_by)
        topic = AcceptedDocumentTypes.objects.get()
        self.assertEqual((self.journal, self.pt), (topic.journal, topic.language))
        self.in_mex.refresh_from_db()
        self.assertFalse(self.in_mex.show_structured_author_instructions)

    def test_topic_is_saved_without_changing_what_is_shown(self):
        self.assertEqual(302, self.post("False", **self.new_topic()).status_code)
        self.assertTrue(AcceptedDocumentTypes.objects.exists())
        self.assertFalse(self.in_scl.show_structured_author_instructions)
        self.assertNotEqual(self.manager, self.in_scl.updated_by)

    def test_choice_can_be_undone(self):
        self.add_topic(SuppDocsRequiredForSubmission)
        self.post("True")
        self.assertTrue(self.in_scl.show_structured_author_instructions)
        self.post("False")
        self.assertFalse(self.in_scl.show_structured_author_instructions)

    def test_choice_requires_a_topic_the_website_can_show(self):
        for data in ({}, self.new_topic(language=False), self.new_topic(text=" ")):
            with self.subTest(data=data):
                self.assertEqual(200, self.post("True", **data).status_code)
                self.assertFalse(self.in_scl.show_structured_author_instructions)

    def test_removing_the_only_topic_does_not_allow_the_choice(self):
        topic = self.add_topic()
        response = self.post(
            "True",
            **{
                **self.new_topic(),
                "accepted_document_types-INITIAL_FORMS": "1",
                "accepted_document_types-0-id": topic.pk,
                "accepted_document_types-0-DELETE": "1",
            },
        )
        self.assertEqual(200, response.status_code)
        self.assertFalse(self.in_scl.show_structured_author_instructions)

    def test_previews_show_each_content(self):
        self.add_html()
        self.add_topic(DigitalAssets, text="Figuras em TIFF")
        html = self.client.get(self.form_url).content.decode()
        self.assertIn("Página clássica", html)
        self.assertIn("Figuras em TIFF", html)
