"""
Depósitos de DOI (DOIDeposit, DOIDepositItem) e permissão de realizar e
alterar depósitos pela conta Crossref (DOIDepositForm)
"""
import json
from datetime import datetime, timezone

from django.contrib.auth.models import Group, Permission
from django.test import TestCase
from django.urls import reverse

from article.models import Article
from core.users.models import User
from doi.models import DOI
from doi_manager import choices
from doi_manager.models import (
    CrossrefAccount,
    CrossRefConfiguration,
    DOIDeposit,
    DOIDepositItem,
    DOIDepositor,
)
from journal.models import Journal


class DepositTestMixin:
    def setUp(self):
        self.user = User.objects.create(username="teste", password="teste")
        self.journal = Journal.objects.create(title="Journal A")
        self.depositor = DOIDepositor.objects.create(name="Depositor A")
        self.prefix = CrossRefConfiguration.objects.create(
            prefix="10.1590", depositor=self.depositor
        )
        self.account = CrossrefAccount.objects.create(
            depositor=self.depositor, login="deposit@example.org"
        )
        self.account.prefixes.add(self.prefix)

    def create_deposit(self, deposit_date=datetime(2024, 3, 1, tzinfo=timezone.utc)):
        return DOIDeposit.objects.create(
            crossref_configuration=self.prefix, deposit_date=deposit_date
        )

    def create_article(self, doi, year):
        article = Article.objects.create(journal=self.journal, pub_date_year=year)
        article.doi.add(DOI.objects.create(value=doi))
        return article


class DOIDepositTest(DepositTestMixin, TestCase):
    def test_depositor_is_the_prefix_depositor_at_deposit_time(self):
        deposit = self.create_deposit()

        new_depositor = DOIDepositor.objects.create(name="Depositor B")
        self.prefix.depositor = new_depositor
        self.prefix.save()
        deposit.save()

        deposit.refresh_from_db()
        self.assertEqual(self.depositor, deposit.depositor)

    def test_add_article(self):
        article = self.create_article("10.1590/abc", "2023")
        deposit = self.create_deposit()

        item = deposit.add_article(article, user=self.user)

        self.assertEqual("10.1590/abc", item.doi)
        self.assertEqual(self.journal, item.journal)
        self.assertEqual(2023, item.publication_year)
        self.assertEqual(choices.ITEM_STATUS_PENDING, item.status)

    def test_item_is_linked_to_article_by_doi(self):
        article = self.create_article("10.1590/XYZ", "2010")
        deposit = self.create_deposit()

        item = DOIDepositItem.objects.create(deposit=deposit, doi="10.1590/xyz")

        self.assertEqual(article, item.article)
        self.assertEqual(2010, item.publication_year)

    def test_content_category(self):
        deposit = self.create_deposit()  # 2024

        def category(year):
            return DOIDepositItem(
                deposit=deposit, doi="10.1590/x", publication_year=year
            ).content_category()

        self.assertEqual(choices.CONTENT_CURRENT, category(2024))
        self.assertEqual(choices.CONTENT_CURRENT, category(2022))
        self.assertEqual(choices.CONTENT_BACKFILE, category(2021))
        self.assertEqual(choices.CONTENT_CURRENT, category(None))
        self.assertEqual(
            choices.CONTENT_CURRENT,
            DOIDepositItem(
                deposit=deposit, doi="10.1590/x", publication_year=2021
            ).content_category(current_years=3),
        )

    def test_update_status_from_items(self):
        deposit = self.create_deposit()
        a = DOIDepositItem.objects.create(deposit=deposit, doi="10.1590/a")
        b = DOIDepositItem.objects.create(deposit=deposit, doi="10.1590/b")

        self.assertEqual(choices.DEPOSIT_STATUS_PREPARED, deposit.update_status_from_items())

        a.status = choices.ITEM_STATUS_SUCCESS
        a.save()
        b.status = choices.ITEM_STATUS_FAILURE
        b.save()
        self.assertEqual(choices.DEPOSIT_STATUS_PARTIAL, deposit.update_status_from_items())

        b.status = choices.ITEM_STATUS_SUCCESS
        b.save()
        self.assertEqual(choices.DEPOSIT_STATUS_SUCCESS, deposit.update_status_from_items())
        self.assertEqual(2, deposit.n_success)


class DOIDepositAdminTest(DepositTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        group = Group.objects.create(name="Other")
        group.permissions.add(
            Permission.objects.get(codename="access_admin"),
            *Permission.objects.filter(content_type__app_label="doi_manager"),
        )
        self.team_user = User.objects.create_user(username="team", password="x")
        self.team_user.groups.add(group)
        self.add_url = reverse("wagtailsnippets_doi_manager_doideposit:add")

    def post_data(self, **extra):
        data = {
            "crossref_configuration": json.dumps({"pk": self.prefix.pk}),
            "crossref_account": str(self.account.pk),
            "status": choices.DEPOSIT_STATUS_PREPARED,
            "deposit_date": "2024-03-01 10:00",
            "items-TOTAL_FORMS": "1",
            "items-INITIAL_FORMS": "0",
            "items-MIN_NUM_FORMS": "0",
            "items-MAX_NUM_FORMS": "1000",
            "items-0-doi": "10.1590/abc",
            "items-0-record_type": choices.RECORD_TYPE_JOURNAL_ARTICLE,
            "items-0-publication_year": "2020",
            "items-0-status": choices.ITEM_STATUS_SUCCESS,
        }
        data.update(extra)
        return data

    def test_user_linked_to_account_can_deposit(self):
        self.account.users.add(self.team_user)
        self.client.force_login(self.team_user)

        response = self.client.post(self.add_url, self.post_data())

        self.assertEqual(302, response.status_code)
        deposit = DOIDeposit.objects.get()
        self.assertEqual(self.team_user, deposit.deposited_by)
        self.assertEqual(self.team_user, deposit.creator)
        self.assertEqual(self.depositor, deposit.depositor)
        self.assertEqual(["10.1590/abc"], [item.doi for item in deposit.items.all()])

        # e vê o depósito na listagem
        response = self.client.get(
            reverse("wagtailsnippets_doi_manager_doideposit:list")
        )
        self.assertEqual([deposit], list(response.context["object_list"]))

    def test_user_not_linked_to_account_cannot_deposit(self):
        self.client.force_login(self.team_user)

        response = self.client.post(self.add_url, self.post_data(crossref_account=""))

        self.assertEqual(200, response.status_code)
        self.assertFalse(DOIDeposit.objects.exists())

    def test_account_must_be_allowed_in_the_prefix(self):
        other_prefix = CrossRefConfiguration.objects.create(prefix="10.5935")
        self.account.users.add(self.team_user)
        other_account = CrossrefAccount.objects.create(
            depositor=self.depositor, login="other@example.org"
        )
        other_account.prefixes.add(other_prefix)
        other_account.users.add(self.team_user)
        self.client.force_login(self.team_user)

        response = self.client.post(
            self.add_url, self.post_data(crossref_account=str(other_account.pk))
        )

        self.assertEqual(200, response.status_code)
        self.assertIn("crossref_account", response.context["form"].errors)
        self.assertFalse(DOIDeposit.objects.exists())

    def test_superuser_can_deposit_without_account(self):
        admin = User.objects.create_superuser(
            username="admin", email="admin@example.org", password="admin"
        )
        self.client.force_login(admin)

        response = self.client.post(self.add_url, self.post_data(crossref_account=""))

        self.assertEqual(302, response.status_code)
        self.assertEqual(admin, DOIDeposit.objects.get().deposited_by)
