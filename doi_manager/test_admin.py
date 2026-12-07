"""
Interface de gestão de DOI (wagtail_hooks) e escopo dos registros por grupo
do usuário (superusuário, Collection Team, Journal Team)
"""
from django.conf import settings
from django.contrib.auth.models import Group, Permission
from django.test import TestCase
from django.urls import reverse

from collection.models import Collection
from core.users.models import User
from doi_manager.models import (
    CrossrefAccount,
    CrossRefConfiguration,
    DOIDepositor,
    JournalDOIPrefix,
)
from journal.models import Journal, SciELOJournal


def url(model_name, action, *args):
    return reverse(f"wagtailsnippets_doi_manager_{model_name}:{action}", args=args)


class DOIManagerAdminTestMixin:
    def setUp(self):
        self.admin = User.objects.create_superuser(
            username="admin", email="admin@example.org", password="admin"
        )
        self.scl = Collection.objects.create(acron3="scl", is_active=True)
        self.arg = Collection.objects.create(acron3="arg", is_active=True)
        self.journal_scl = self.add_journal("Journal SCL", self.scl, "0001-0001")
        self.journal_arg = self.add_journal("Journal ARG", self.arg, "0002-0002")

        self.depositor_scl = DOIDepositor.objects.create(name="Depositor SCL")
        self.prefix_scl = CrossRefConfiguration.objects.create(
            prefix="10.1590", depositor=self.depositor_scl
        )
        self.period_scl = JournalDOIPrefix.objects.create(
            journal=self.journal_scl, crossref_configuration=self.prefix_scl
        )
        self.depositor_arg = DOIDepositor.objects.create(name="Depositor ARG")
        self.prefix_arg = CrossRefConfiguration.objects.create(
            prefix="10.4321", depositor=self.depositor_arg
        )
        self.period_arg = JournalDOIPrefix.objects.create(
            journal=self.journal_arg, crossref_configuration=self.prefix_arg
        )

    def add_journal(self, title, collection, issn):
        journal = Journal.objects.create(title=title)
        SciELOJournal.objects.create(
            journal=journal, collection=collection, issn_scielo=issn
        )
        return journal

    def create_team_user(self, username, group_name):
        group, _ = Group.objects.get_or_create(name=group_name)
        group.permissions.add(
            Permission.objects.get(codename="access_admin"),
            *Permission.objects.filter(content_type__app_label="doi_manager"),
        )
        user = User.objects.create_user(username=username, password="x")
        user.groups.add(group)
        return user

    def listed(self, model_name):
        response = self.client.get(url(model_name, "list"))
        self.assertEqual(200, response.status_code)
        return set(response.context["object_list"])


class SuperuserTest(DOIManagerAdminTestMixin, TestCase):
    def test_lists_all(self):
        self.client.force_login(self.admin)

        self.assertEqual(
            {self.depositor_scl, self.depositor_arg}, self.listed("doidepositor")
        )
        self.assertEqual(
            {self.prefix_scl, self.prefix_arg}, self.listed("crossrefconfiguration")
        )
        self.assertEqual(
            {self.period_scl, self.period_arg}, self.listed("journaldoiprefix")
        )

    def test_prefix_edit_page_lists_journal_periods(self):
        self.client.force_login(self.admin)

        response = self.client.get(
            url("crossrefconfiguration", "edit", self.prefix_scl.pk)
        )

        self.assertEqual(200, response.status_code)
        self.assertContains(response, "journal_periods-TOTAL_FORMS")


class CollectionTeamTest(DOIManagerAdminTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.user = self.create_team_user("scl_team", settings.COLLECTION_TEAM)
        self.user.collection.add(self.scl)
        self.client.force_login(self.user)

    def test_lists_only_records_of_own_collection_journals(self):
        self.assertEqual({self.depositor_scl}, self.listed("doidepositor"))
        self.assertEqual({self.prefix_scl}, self.listed("crossrefconfiguration"))
        self.assertEqual({self.period_scl}, self.listed("journaldoiprefix"))

    def test_edit_out_of_scope_is_denied(self):
        response = self.client.get(url("doidepositor", "edit", self.depositor_arg.pk))
        self.assertNotEqual(200, response.status_code)

        response = self.client.get(url("doidepositor", "edit", self.depositor_scl.pk))
        self.assertEqual(200, response.status_code)

    def test_created_depositor_is_listed_for_creator(self):
        response = self.client.post(
            url("doidepositor", "add"), {"name": "New depositor", "is_active": "on"}
        )
        self.assertEqual(302, response.status_code)

        depositor = DOIDepositor.objects.get(name="New depositor")
        self.assertEqual(self.user, depositor.creator)
        self.assertIn(depositor, self.listed("doidepositor"))


    def test_edit_sets_updated_by(self):
        response = self.client.post(
            url("doidepositor", "edit", self.depositor_scl.pk),
            {"name": "Depositor SCL (edited)", "is_active": "on"},
        )
        self.assertEqual(302, response.status_code)

        self.depositor_scl.refresh_from_db()
        self.assertEqual("Depositor SCL (edited)", self.depositor_scl.name)
        self.assertEqual(self.user, self.depositor_scl.updated_by)

class JournalTeamTest(DOIManagerAdminTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.user = self.create_team_user("journal_team", settings.JOURNAL_TEAM)
        self.user.journal.add(self.journal_arg)
        self.client.force_login(self.user)

    def test_lists_only_records_of_own_journals(self):
        self.assertEqual({self.depositor_arg}, self.listed("doidepositor"))
        self.assertEqual({self.prefix_arg}, self.listed("crossrefconfiguration"))
        self.assertEqual({self.period_arg}, self.listed("journaldoiprefix"))

    def test_delete_out_of_scope_is_denied(self):
        response = self.client.post(url("journaldoiprefix", "delete", self.period_scl.pk))

        # acesso negado: o Wagtail redireciona para o painel
        self.assertNotEqual(url("journaldoiprefix", "list"), response.get("Location"))
        self.assertTrue(JournalDOIPrefix.objects.filter(pk=self.period_scl.pk).exists())

    def test_delete_in_scope(self):
        response = self.client.post(url("journaldoiprefix", "delete", self.period_arg.pk))

        self.assertEqual(url("journaldoiprefix", "list"), response.get("Location"))
        self.assertFalse(JournalDOIPrefix.objects.filter(pk=self.period_arg.pk).exists())


class UserWithoutTeamTest(DOIManagerAdminTestMixin, TestCase):
    def test_lists_nothing(self):
        user = self.create_team_user("no_team", "Other")
        self.client.force_login(user)

        self.assertEqual(set(), self.listed("doidepositor"))


class CrossrefAccountUserTest(DOIManagerAdminTestMixin, TestCase):
    """
    Usuário sem Collection Team / Journal Team, vinculado a uma conta Crossref
    """

    def setUp(self):
        super().setUp()
        self.account = CrossrefAccount.objects.create(
            depositor=self.depositor_arg, login="arg@example.org"
        )
        self.account.prefixes.add(self.prefix_arg)
        self.user = self.create_team_user("crossref_user", "Other")
        self.account.users.add(self.user)
        self.client.force_login(self.user)

    def test_lists_records_of_linked_account(self):
        self.assertEqual({self.account}, self.listed("crossrefaccount"))
        self.assertEqual({self.depositor_arg}, self.listed("doidepositor"))
        self.assertEqual({self.prefix_arg}, self.listed("crossrefconfiguration"))

    def test_collection_team_lists_accounts_of_own_journals(self):
        user = self.create_team_user("arg_team", settings.COLLECTION_TEAM)
        user.collection.add(self.arg)
        self.client.force_login(user)

        self.assertEqual({self.account}, self.listed("crossrefaccount"))

        user.collection.set([self.scl])
        self.assertEqual(set(), self.listed("crossrefaccount"))
