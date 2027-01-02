import json
from datetime import date
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.messages.storage.fallback import FallbackStorage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory, TestCase
from django.utils import translation
from wagtail.admin.panels import get_edit_handler
from wagtail.documents.models import Document

from collection.models import Collection
from core.models import Gender
from editorialboard.models import (
    EditorialBoardHTML,
    EditorialBoardMember,
    EditorialBoardMemberFile,
)
from editorialboard.tasks import collect_editorial_board_html
from editorialboard.views import import_file_ebm
from journal.models import Journal, SciELOJournal
from journal.tasks import fetch_classic_website_page_html
from journal.tests.test_classic_website_page import EDITORS_PAGE, FakeSession
from location.models import Location
from organization.models import Organization
from researcher.models import NewResearcher, ResearcherIds, ResearcherOrcid

User = get_user_model()


def get_editorialboard_form(instance, **fields):
    """
    Formulário com dados (bound), como o admin o recebe.

    EditorialboardForm é o base_form_class; a classe usada pelo admin
    (com model e campos definidos) é gerada a partir dos panels.
    """
    data = {
        # management form do InlinePanel role_editorial_board
        "role_editorial_board-TOTAL_FORMS": "0",
        "role_editorial_board-INITIAL_FORMS": "0",
        "role_editorial_board-MIN_NUM_FORMS": "0",
        "role_editorial_board-MAX_NUM_FORMS": "1000",
    }
    data.update(fields)
    form_class = get_edit_handler(EditorialBoardMember).get_form_class()
    return form_class(data=data, instance=instance)


def autocomplete_value(obj):
    # formato esperado pelo widget de AutocompletePanel
    return json.dumps({"pk": obj.pk})


class EditorialBoardMemberTest(TestCase):
    def setUp(self):
        self.user = User.objects.create(username="user")
        self.journal = Journal.objects.create(title="Revista XXXX")
        self.gender = Gender.create_or_update(user=self.user, code="F", gender="F")
        self.location = Location.create_or_update(
            self.user,
            city_name="São Paulo",
            country_text="Brasil",
            country_acronym="BR",
            country_name=None,
            state_name="São Paulo",
            state_acronym="SP",
        )
        self.organization = Organization.create_or_update(
            user=self.user,
            name="Name of institution",
            acronym="NOI",
            url="www.teste.com.br",
            location=self.location,
            institution_type_mec="outros",
            is_official=True,
        )
        self.orcid = ResearcherOrcid.get_or_create(
            user=self.user,
            orcid="0000-0002-9147-0547",
        )
        self.researcher = NewResearcher.get_or_create(
            self.user,
            given_names="Anna",
            last_name="Taomeaome",
            suffix="Jr.",
            orcid=self.orcid,
            affiliation=self.organization,
            gender=self.gender,
            gender_identification_status="DECLARED",
        )
        self.researcher.add_lattes_id("1234567890123456", self.user)
        self.researcher.add_email("user@dom.org", self.user)

    def test_create_or_update_location(self):
        self.assertEqual("Brasil", self.location.country.name)
        self.assertEqual("São Paulo", self.location.city.name)
        self.assertEqual("SP", self.location.state.acronym)

    def test_create_or_update_researcher(self):
        editorial_board_member = EditorialBoardMember.create_or_update(
            user=self.user,
            researcher=self.researcher,
            journal=self.journal,
            declared_role="editor de seção",
            std_role=None,
            editorial_board_initial_year="2010-03-01",
            editorial_board_final_year="2012-03-01",
        )
        self.assertEqual(
            "São Paulo",
            editorial_board_member.researcher.affiliation.location.state.name,
        )
        self.assertEqual(
            "São Paulo",
            editorial_board_member.researcher.affiliation.location.city.name,
        )
        self.assertEqual(
            "Brasil",
            editorial_board_member.researcher.affiliation.location.country.name,
        )
        self.assertEqual(
            "Name of institution",
            editorial_board_member.researcher.affiliation.name,
        )
        self.assertEqual("F", editorial_board_member.researcher.gender.code)
        self.assertEqual("F", editorial_board_member.researcher.gender.gender)
        self.assertEqual(
            "DECLARED", editorial_board_member.researcher.gender_identification_status
        )
        self.assertEqual(
            "Anna Taomeaome Jr.", editorial_board_member.researcher.fullname
        )

        self.assertEqual(
            "1234567890123456",
            editorial_board_member.researcher.researcher_ids.filter(
                source_name="LATTES"
            )
            .first()
            .identifier,
        )

        self.assertEqual(
            "0000-0002-9147-0547",
            editorial_board_member.researcher.orcid.orcid,
        )
        self.assertEqual(
            "user@dom.org",
            editorial_board_member.researcher.researcher_ids.filter(source_name="EMAIL")
            .first()
            .identifier,
        )

    def test_editorial_board_member_create_or_update(self):
        editorial_board = EditorialBoardMember.create_or_update(
            user=self.user,
            journal=self.journal,
            researcher=self.researcher,
            declared_role="editor de seção",
            editorial_board_initial_year="2010-01-01",
            editorial_board_final_year="2012-01-01",
        )
        self.assertEqual(self.researcher, editorial_board.researcher)
        self.assertEqual("Revista XXXX", editorial_board.journal.title)
        self.assertEqual(
            1,
            EditorialBoardMember.objects.get(
                journal=self.journal
            ).role_editorial_board.count(),
        )
        self.assertEqual(
            "editor de seção",
            EditorialBoardMember.objects.get(journal=self.journal)
            .role_editorial_board.first()
            .role.declared_role,
        )


class ImportFileEBMTest(TestCase):
    def setUp(self):
        self.user = User.objects.create(username="user")
        self.journal = Journal.objects.create(title="Revista XXXX")
        self.csv_content = """Nome do membro;Sobrenome;Periódico;Suffix;declared_person_name;CV Lattes;ORCID iD;Email;Gender;institution_city_name;institution_state_text;institution_state_acronym;institution_state_name;institution_country_text;institution_country_acronym;institution_country_name;institution_div1;institution_div2;Instituição;Cargo / instância do membro;Data
John;Doe;Revista XXXX;Jr;John Doe;lattes;0000-0000-0000-0001;john@doe.com;M;City;State;ST;State Name;Country;CN;Country Name;Div1;Div2;Institution;Editor;2020"""
        self.factory = RequestFactory()

    def create_editorial_file(self, csv_content):
        csv_file = SimpleUploadedFile(
            name="test.csv",
            content=csv_content.encode("utf-8"),
            content_type="text/csv",
        )
        document = Document.objects.create(title="Test CSV", file=csv_file)

        return EditorialBoardMemberFile.objects.create(attachment=document)

    def add_messages_middleware(self, request):
        """Add session and messages middleware to the request."""
        from django.contrib.messages.middleware import MessageMiddleware
        from django.contrib.sessions.middleware import SessionMiddleware

        # Pass a dummy get_response function to the middleware
        SessionMiddleware(lambda req: None).process_request(request)
        MessageMiddleware(lambda req: None).process_request(request)
        request.session.save()
        request._messages = FallbackStorage(request)
        return request

    def test_import_file_edm(self):
        editorial_file = self.create_editorial_file(self.csv_content)
        request = self.factory.get(f"/import-ebm/?file_id={editorial_file.pk}")
        request.user = self.user
        request.META["HTTP_REFERER"] = "/some-valid-url/"
        request = self.add_messages_middleware(request)
        response = import_file_ebm(request)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Location.objects.all().count(), 1)
        self.assertEqual(NewResearcher.objects.all().count(), 1)
        self.assertEqual(EditorialBoardMember.objects.all().count(), 1)

        member = EditorialBoardMember.objects.first()
        member_researcher = member.researcher

        self.assertEqual(member_researcher.fullname, "John Doe Jr")
        self.assertEqual(member_researcher.affiliation.name, "Institution")
        self.assertEqual(member_researcher.orcid.orcid, "0000-0000-0000-0001")
        self.assertEqual(member.journal.title, "Revista XXXX")

        member_role_editorial_board = member.role_editorial_board.first()
        self.assertEqual(member_role_editorial_board.role.declared_role, "Editor")
        self.assertEqual(member_role_editorial_board.initial_year, date(2020, 1, 1))
        self.assertEqual(member_role_editorial_board.final_year, date(2020, 1, 1))


class EditorialBoardMemberFormTest(TestCase):
    """Tests for the manual input form functionality"""

    def setUp(self):
        from location.models import Country

        self.user = User.objects.create(username="user")
        self.journal = Journal.objects.create(title="Revista Test")
        self.location = Location.create_or_update(
            self.user,
            city_name="São Paulo",
            country_text="Brasil",
            country_acronym="BR",
            country_name="Brasil",
            state_name="São Paulo",
            state_acronym="SP",
        )
        # Get the Country object for tests
        self.country = self.location.country

    def test_manual_input_creates_researcher(self):
        """Test that manual input creates a new researcher"""
        # Create form data with manual fields
        form_data = {
            "manual_given_names": "João",
            "manual_last_name": "Silva",
            "manual_suffix": "Jr.",
            "manual_institution_name": "Universidade de São Paulo",
            "manual_institution_acronym": "USP",
            "manual_institution_city": "São Paulo",
            "manual_institution_state": "São Paulo",
            "manual_institution_country": autocomplete_value(self.country),
            "manual_orcid": "0000-0001-2345-6789",
            "manual_lattes": "1234567890123456",  # Valid 16-digit Lattes ID
            "manual_email": "joao.silva@usp.br",
        }

        # Create editorial board member
        ebm = EditorialBoardMember(journal=self.journal)

        # Create the form
        form = get_editorialboard_form(ebm, **form_data)
        self.assertTrue(form.is_valid(), form.errors)

        # Manually call save_all to test the logic
        saved_instance = form.save_all(self.user)

        # Verify researcher was created
        self.assertIsNotNone(saved_instance.researcher)
        self.assertEqual(saved_instance.researcher.given_names, "João")
        self.assertEqual(saved_instance.researcher.last_name, "Silva")
        self.assertEqual(saved_instance.researcher.suffix, "Jr.")

        # Verify affiliation was created
        self.assertIsNotNone(saved_instance.researcher.affiliation)
        self.assertEqual(
            saved_instance.researcher.affiliation.name, "Universidade de São Paulo"
        )

        # Verify ORCID was created and linked
        self.assertIsNotNone(saved_instance.researcher.orcid)
        self.assertEqual(saved_instance.researcher.orcid.orcid, "0000-0001-2345-6789")

        # Verify Lattes ID was created and linked
        lattes_ids = ResearcherIds.objects.filter(
            researcher=saved_instance.researcher, source_name="LATTES"
        )
        self.assertEqual(
            list(lattes_ids.values_list("identifier", flat=True)), ["1234567890123456"]
        )

        # Verify Email was created and linked
        email_ids = ResearcherIds.objects.filter(
            researcher=saved_instance.researcher, source_name="EMAIL"
        )
        self.assertEqual(
            list(email_ids.values_list("identifier", flat=True)), ["joao.silva@usp.br"]
        )

    def test_manual_input_without_researcher_requires_names(self):
        """Test that form validation requires names when no researcher selected"""
        # Create form data without required fields
        form_data = {
            "manual_institution_name": "Universidade de São Paulo",
        }

        ebm = EditorialBoardMember(journal=self.journal)
        form = get_editorialboard_form(ebm, **form_data)

        # LANGUAGE_CODE é pt-br; verifica a mensagem original
        with translation.override("en"):
            # Test that clean adds the expected validation error
            self.assertFalse(form.is_valid())

            # Verify the error message content
            self.assertIn("given names and last name", str(form.non_field_errors()))

    def test_existing_researcher_selection_skips_manual_input(self):
        """Test that selecting existing researcher skips manual input processing"""
        # Create an existing researcher
        organization = Organization.create_or_update(
            user=self.user,
            name="Test University",
            acronym="TU",
            location=self.location,
        )

        existing_researcher = NewResearcher.get_or_create(
            self.user,
            given_names="Maria",
            last_name="Santos",
            suffix="",
            affiliation=organization,
        )

        # Create form data with both researcher and manual fields
        ebm = EditorialBoardMember(journal=self.journal)
        form = get_editorialboard_form(
            ebm,
            researcher=autocomplete_value(existing_researcher),
            manual_given_names="João",
            manual_last_name="Silva",
        )
        self.assertTrue(form.is_valid(), form.errors)
        saved_instance = form.save_all(self.user)

        # Verify that existing researcher is used (not manual input)
        self.assertEqual(saved_instance.researcher.given_names, "Maria")
        self.assertEqual(saved_instance.researcher.last_name, "Santos")

    def test_invalid_orcid_format_raises_error(self):
        """Test that invalid ORCID format raises ValidationError"""
        from django.core.exceptions import ValidationError

        from researcher.utils import clean_orcid

        # Test invalid ORCID formats
        # (clean_orcid valida somente o formato; o dígito verificador é
        # validado por ResearcherOrcid.validate_orcid)
        invalid_orcids = [
            "0000-0001-2345-678",  # Too short
            "0000-0001-2345-67890",  # Too long
            "invalid-orcid",  # Invalid format
        ]

        for invalid_orcid in invalid_orcids:
            with self.assertRaises(ValidationError):
                clean_orcid(invalid_orcid)

        # Test valid ORCID formats
        valid_orcids = [
            "0000-0001-2345-6789",
            "0000-0002-9999-999X",
            "https://orcid.org/0000-0001-2345-6789",
            "http://orcid.org/0000-0002-9999-999X",
        ]

        for valid_orcid in valid_orcids:
            cleaned = clean_orcid(valid_orcid)
            self.assertIsNotNone(cleaned)
            self.assertRegex(cleaned, r"^\d{4}-\d{4}-\d{4}-\d{3}[0-9X]$")


class EditorialBoardHTMLCollectTest(TestCase):
    def setUp(self):
        self.journal = Journal.objects.create(title="Revista XXXX")
        self.items = {}
        for acron3 in ("mex", "scl"):
            collection = Collection.objects.create(
                acron3=acron3, domain=f"www.{acron3}.org", is_active=True
            )
            self.items[acron3] = SciELOJournal.objects.create(
                collection=collection, journal=self.journal, journal_acron="aaba"
            )

    def test_collect_dispatches_edboard_with_the_editors_anchor(self):
        with patch("journal.tasks.group") as mocked_group:
            collect_editorial_board_html(
                editors_anchor_collection_acron_list=["scl"],
                base_url="https://classic.example.org",
            )

        kwargs = {
            signature.kwargs["scielo_journal_id"]: signature.kwargs
            for signature in mocked_group.call_args.args[0]
        }
        self.assertTrue(kwargs[self.items["scl"].id]["anchor"])
        self.assertFalse(kwargs[self.items["mex"].id]["anchor"])
        for item in kwargs.values():
            self.assertEqual("editorialboard.EditorialBoardHTML", item["model_label"])
            self.assertEqual("https://classic.example.org", item["base_url"])
        mocked_group.return_value.apply_async.assert_called_once()

    def test_edboard_page_is_cut_at_the_editors_anchor(self):
        session = FakeSession({"e": EDITORS_PAGE.encode("utf-8")})
        with patch(
            "journal.sources.classic_website_page.curl_requests.Session",
            return_value=session,
        ):
            fetch_classic_website_page_html(
                model_label="editorialboard.EditorialBoardHTML",
                scielo_journal_id=self.items["scl"].id,
                anchor=True,
            )

        self.assertEqual(
            "https://www.scl.org/revistas/aaba/eedboard.htm", session.calls[0]
        )
        obj = EditorialBoardHTML.objects.get(
            scielo_journal=self.items["scl"], language="es"
        )
        self.assertIn("Carlos Augusto Monteiro", obj.extracted_html)
        self.assertNotIn("Submit the manuscript", obj.extracted_html)
