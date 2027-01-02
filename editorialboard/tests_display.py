from importlib import import_module

from django.apps import apps
from django.contrib.auth.models import Group, Permission
from django.test import RequestFactory, TestCase
from django.urls import reverse
from wagtail.models import Page, Site
from wagtail.permissions import policy_registry

from collection.models import Collection
from config.settings.base import COLLECTION_TEAM, JOURNAL_TEAM
from core.users.models import User
from editorialboard import choices
from editorialboard.display import editorial_board_section
from editorialboard.models import (
    EditorialBoardHTML,
    EditorialBoardMember,
    RoleEditorialBoard,
    RoleModel,
)
from editorialboard.proxys import JournalProxyEditorialBoard
from journal.choices import CLASSIC_WEBSITE_PAGE_FETCH_STATUS_OK
from journal.models import Journal, OfficialJournal, SciELOJournal
from journal.permissions import filter_by_user_journals
from journal.proxys import (
    JournalProxyAdminOnly,
    JournalProxyEditor,
    JournalProxyPanelInstructionsForAuthors,
    JournalProxyPanelPolicy,
)
from journalpage.models import JournalPage
from researcher.models import NewResearcher


class EditorialBoardBaseTest(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser(username="adm", password="x")
        self.scl = Collection.objects.create(acron3="scl", main_name="Brasil")
        self.mex = Collection.objects.create(acron3="mex", main_name="México")
        self.journal = Journal.objects.create(title="Revista A")
        self.other = Journal.objects.create(title="Revista B")
        self.in_scl = SciELOJournal.objects.create(
            journal=self.journal, collection=self.scl, journal_acron="ra"
        )
        self.in_mex = SciELOJournal.objects.create(
            journal=self.journal, collection=self.mex, journal_acron="ra"
        )
        SciELOJournal.objects.create(
            journal=self.other, collection=self.mex, journal_acron="rb"
        )
        self.role = RoleModel.objects.create(std_role=choices.EDITOR_IN_CHIEF)

    def add_member(self, last_name="Silva", journal=None, role=True, researcher=False):
        member = EditorialBoardMember.objects.create(
            journal=journal or self.journal,
            manual_given_names="Ana",
            manual_last_name=last_name,
            researcher=(
                NewResearcher.objects.create(given_names="Ana", last_name=last_name)
                if researcher
                else None
            ),
        )
        if role:
            RoleEditorialBoard.objects.create(editorial_board=member, role=self.role)
        return member

    def add_html(self, scielo_journal=None):
        return EditorialBoardHTML.objects.create(
            scielo_journal=scielo_journal or self.in_scl,
            language="pt",
            status=CLASSIC_WEBSITE_PAGE_FETCH_STATUS_OK,
            source_url="https://classic.example.org/pedboard.htm",
            extracted_html="<body><p onclick='x()'>Página clássica</p><script>x()</script></body>",
        )

    def create_user(self, group, **relations):
        user = User.objects.create_user(username=group, password="x")
        team, _created = Group.objects.get_or_create(name=group)
        team.permissions.set(
            Permission.objects.filter(
                codename__in=[
                    "access_admin",
                    *(
                        f"change_{model._meta.model_name}"
                        for model in (
                            JournalProxyEditor,
                            JournalProxyPanelInstructionsForAuthors,
                            JournalProxyPanelPolicy,
                            JournalProxyEditorialBoard,
                            JournalProxyAdminOnly,
                        )
                    ),
                    "add_editorialboardmember",
                    "change_editorialboardmember",
                    "delete_editorialboardmember",
                ]
            )
        )
        user.groups.add(team)
        for name, value in relations.items():
            getattr(user, name).add(value)
        return user

    def url(self, model, view, *args):
        return reverse(model.snippet_viewset.get_url_name(view), args=args)

    def board_url(self, journal):
        return self.url(JournalProxyEditorialBoard, "edit", journal.pk)


class DisplayRuleTest(EditorialBoardBaseTest):
    def shown(self):
        self.in_scl.refresh_from_db()
        context = editorial_board_section.get_context(self.in_scl, "pt-br")
        return bool(context["editorial_board"]), context["edboard_html"]

    def test_members_do_not_replace_the_page_before_the_choice(self):
        self.add_html()
        self.add_member()
        self.assertEqual((False, True), (self.shown()[0], bool(self.shown()[1])))

    def test_members_replace_the_page_after_the_choice(self):
        self.add_html()
        self.add_member()
        SciELOJournal.objects.update(show_structured_editorial_board=True)
        self.assertEqual((True, None), self.shown())

    def test_falls_back_when_the_choice_has_no_content(self):
        self.add_member()
        self.assertEqual((True, None), self.shown())
        EditorialBoardMember.objects.all().delete()
        self.add_html()
        SciELOJournal.objects.update(show_structured_editorial_board=True)
        self.assertIn("Página clássica", self.shown()[1])

    def test_board_has_names_even_without_researcher(self):
        self.add_member("Manual")
        self.add_member("Pesquisadora", researcher=True)
        self.add_member("Sem papel", role=False)
        board = EditorialBoardMember.get_editorial_board_with_role(self.journal)
        self.assertEqual(
            {"Ana Manual", "Ana Pesquisadora"},
            {item["fullname"] for item in board[choices.EDITOR_IN_CHIEF]},
        )

    def test_board_queries_do_not_grow_with_members(self):
        for i in range(2):
            self.add_member(f"A{i}", researcher=True)
        with self.assertNumQueries(4):
            EditorialBoardMember.get_editorial_board_with_role(self.journal)
        for i in range(5):
            self.add_member(f"B{i}", researcher=True)
        with self.assertNumQueries(4):
            EditorialBoardMember.get_editorial_board_with_role(self.journal)

    def test_migration_keeps_what_is_shown(self):
        migration = import_module(
            "editorialboard.migrations.0015_mantem_exibicao_do_corpo_editorial"
        )
        self.add_member(researcher=True)
        self.add_member("Manual", journal=self.other)
        migration.keep_current_display(apps, None)
        self.assertEqual(
            {self.journal.pk},
            set(
                SciELOJournal.objects.filter(
                    show_structured_editorial_board=True
                ).values_list("journal", flat=True)
            ),
        )


class JournalPageTest(EditorialBoardBaseTest):
    def get_html(self):
        page = Page.get_first_root_node().add_child(
            instance=JournalPage(title="Journal", slug="journal-test")
        )
        Site.objects.update_or_create(
            is_default_site=True, defaults={"hostname": "localhost", "root_page": page}
        )
        request = RequestFactory().get("/")
        request.LANGUAGE_CODE = "pt-br"
        request.user = self.admin
        self.journal.official = OfficialJournal.objects.create(title="Revista A")
        self.journal.save()
        return page.journal_bibliographic_info_page(
            request, "scl", "ra"
        ).content.decode()

    def test_shows_the_classic_page_until_the_choice(self):
        self.add_html()
        self.add_member()
        html = self.get_html()
        self.assertIn("Página clássica", html)
        self.assertNotIn("Ana Silva", html)

    def test_shows_member_names_after_the_choice(self):
        self.add_html()
        self.add_member()
        SciELOJournal.objects.update(show_structured_editorial_board=True)
        html = self.get_html()
        self.assertIn("Ana Silva", html)
        self.assertNotIn("Página clássica", html)


class EditorialBoardFormTest(EditorialBoardBaseTest):
    def setUp(self):
        super().setUp()
        self.manager = self.create_user(COLLECTION_TEAM, collection=self.scl)
        self.client.force_login(self.manager)

    def choose(self, scielo_journal, value):
        name = f"scielo_journal_{scielo_journal.pk}-structured"
        return self.client.post(self.board_url(self.journal), {name: value})

    def test_tabs_in_order(self):
        self.add_html()
        self.add_member()
        html = self.client.get(self.board_url(self.journal)).content.decode()
        positions = [
            html.index(f'id="tab-{name}"')
            for name in ("display", "members", "classic_website")
        ]
        self.assertEqual(sorted(positions), positions)
        self.assertIn('sandbox=""', html)
        self.assertNotIn("onclick=&", html)

    def test_only_the_user_collections_are_offered(self):
        html = self.client.get(self.board_url(self.journal)).content.decode()
        self.assertIn(f"scielo_journal_{self.in_scl.pk}-", html)
        self.assertNotIn(f"scielo_journal_{self.in_mex.pk}-", html)

    def test_choice_changes_only_the_user_collection(self):
        self.add_member()
        self.assertEqual(302, self.choose(self.in_scl, "True").status_code)
        self.in_scl.refresh_from_db()
        self.in_mex.refresh_from_db()
        self.assertTrue(self.in_scl.show_structured_editorial_board)
        self.assertEqual(self.manager, self.in_scl.updated_by)
        self.assertFalse(self.in_mex.show_structured_editorial_board)

        self.choose(self.in_scl, "False")
        self.in_scl.refresh_from_db()
        self.assertFalse(self.in_scl.show_structured_editorial_board)

    def test_choice_requires_a_member_with_role(self):
        self.add_member(role=False)
        self.assertEqual(200, self.choose(self.in_scl, "True").status_code)
        self.in_scl.refresh_from_db()
        self.assertFalse(self.in_scl.show_structured_editorial_board)

    def member_data(self, journal):
        return {
            "journal": '{"pk": %d}' % journal.pk,
            "researcher": "null",
            "manual_given_names": "Ana",
            "manual_last_name": "Nova",
            "manual_institution_country": "null",
            "role_editorial_board-TOTAL_FORMS": "1",
            "role_editorial_board-INITIAL_FORMS": "0",
            "role_editorial_board-0-role": '{"pk": %d}' % self.role.pk,
        }

    def test_add_member_creates_the_researcher_and_goes_back(self):
        response = self.client.post(
            self.url(EditorialBoardMember, "add"), self.member_data(self.journal)
        )
        self.assertRedirects(
            response,
            self.board_url(self.journal) + "#tab-members",
            fetch_redirect_response=False,
        )
        member = EditorialBoardMember.objects.get()
        self.assertEqual("Ana Nova", member.researcher.fullname)
        self.assertEqual(self.manager, member.creator)
        self.assertIsNotNone(member.current_role)

    def test_add_member_form_starts_with_the_journal(self):
        response = self.client.get(
            self.url(EditorialBoardMember, "add"), {"journal": self.journal.pk}
        )
        self.assertContains(response, "Revista A")

    def test_cannot_add_member_to_other_journal(self):
        response = self.client.post(
            self.url(EditorialBoardMember, "add"), self.member_data(self.other)
        )
        self.assertEqual(200, response.status_code)
        self.assertFalse(EditorialBoardMember.objects.exists())


class JournalAccessTest(EditorialBoardBaseTest):
    forms = (
        JournalProxyEditorialBoard,
        JournalProxyPanelInstructionsForAuthors,
        JournalProxyPanelPolicy,
        JournalProxyEditor,
    )

    def assertAccess(self, user):
        """O usuário só tem acesso a self.journal, não a self.other."""
        self.client.force_login(user)
        # o Wagtail responde a PermissionDenied redirecionando para a página inicial
        home = reverse("wagtailadmin_home")
        for model in self.forms:
            with self.subTest(model=model.__name__):
                allowed = self.client.get(self.url(model, "edit", self.journal.pk))
                self.assertEqual(200, allowed.status_code)
                for view in ("edit", "history", "usage", "inspect"):
                    denied = self.client.get(self.url(model, view, self.other.pk))
                    self.assertRedirects(denied, home, fetch_redirect_response=False)
        denied = self.client.get(
            self.url(JournalProxyAdminOnly, "edit", self.journal.pk)
        )
        self.assertRedirects(denied, home, fetch_redirect_response=False)

        member = self.add_member(journal=self.other)
        for view in ("edit", "delete"):
            denied = self.client.post(self.url(EditorialBoardMember, view, member.pk))
            self.assertRedirects(denied, home, fetch_redirect_response=False)
        self.assertTrue(EditorialBoardMember.objects.filter(pk=member.pk).exists())
        policy = policy_registry.get_by_type(EditorialBoardMember)
        self.assertFalse(
            policy.user_has_permission_for_instance(user, "delete", member)
        )

        response = self.client.get(self.url(JournalProxyEditor, "list"))
        self.assertContains(response, "Revista A")
        self.assertNotContains(response, "Revista B")
        for model in self.forms:
            self.assertContains(response, self.url(model, "edit", self.journal.pk))
        self.assertNotContains(
            response, self.url(JournalProxyAdminOnly, "edit", self.journal.pk)
        )

    def test_collection_team(self):
        self.assertAccess(self.create_user(COLLECTION_TEAM, collection=self.scl))

    def test_journal_team(self):
        self.assertAccess(self.create_user(JOURNAL_TEAM, journal=self.journal))

    def test_user_without_team(self):
        user = User.objects.create_user(username="x", password="x")
        self.assertFalse(filter_by_user_journals(Journal.objects.all(), user).exists())

    def test_superuser_opens_every_form_and_listing(self):
        self.client.force_login(self.admin)
        for model in (
            *self.forms,
            JournalProxyAdminOnly,
            Journal,
            SciELOJournal,
            EditorialBoardMember,
            EditorialBoardHTML,
        ):
            with self.subTest(model=model.__name__):
                self.assertEqual(
                    200, self.client.get(self.url(model, "list")).status_code
                )
        for model in (*self.forms, JournalProxyAdminOnly, Journal):
            with self.subTest(model=model.__name__):
                self.assertEqual(
                    200,
                    self.client.get(self.url(model, "edit", self.other.pk)).status_code,
                )

    def test_menu_has_one_entry_for_the_journal_forms(self):
        self.client.force_login(self.create_user(COLLECTION_TEAM, collection=self.scl))
        html = self.client.get(self.url(JournalProxyEditor, "list")).content.decode()
        menu = html[html.index("wagtail-sidebar-props") :]
        self.assertIn(self.url(JournalProxyEditor, "list"), menu)
        for model in self.forms[:-1]:
            self.assertNotIn(f'"{self.url(model, "list")}"', menu)

    def test_incomplete_board_filter(self):
        self.add_member(role=False)
        self.add_member(journal=self.other)
        self.client.force_login(self.admin)
        response = self.client.get(
            self.url(JournalProxyEditor, "list"), {"incomplete_editorial_board": "true"}
        )
        self.assertContains(response, "Revista A")
        self.assertNotContains(response, "Revista B")
