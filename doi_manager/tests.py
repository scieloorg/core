from datetime import date

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils.translation import gettext_lazy as _

from core.users.models import User
from doi_manager.exceptions import CrossrefPasswordError
from doi_manager.models import CrossRefConfiguration, DOIDepositor, JournalDOIPrefix
from journal.models import Journal


class DOIManagerTestMixin:
    def setUp(self):
        self.user = User.objects.create(username="teste", password="teste")
        self.journal = Journal.objects.create(creator=self.user, title="Journal A")
        self.other_journal = Journal.objects.create(creator=self.user, title="Journal B")
        self.depositor = DOIDepositor.objects.create(
            creator=self.user,
            name="Depositor A",
            depositor_name="dep_a",
            depositor_email_address="dep_a@example.org",
            registrant="Registrant A",
        )
        self.prefix = CrossRefConfiguration.objects.create(
            creator=self.user, prefix="10.1590", depositor=self.depositor
        )

    def add_period(self, journal, prefix, start_date=None, end_date=None):
        return JournalDOIPrefix.objects.create(
            creator=self.user,
            journal=journal,
            crossref_configuration=prefix,
            start_date=start_date,
            end_date=end_date,
        )


class CrossRefConfigurationDataTest(DOIManagerTestMixin, TestCase):
    def test_data_comes_from_depositor(self):
        self.assertEqual(
            {
                "depositor_name": "dep_a",
                "depositor_email_address": "dep_a@example.org",
                "registrant": "Registrant A",
                "crossmark_policy": None,
            },
            CrossRefConfiguration.get_data("10.1590"),
        )

    def test_data_has_crossmark_policy(self):
        self.prefix.crossmark_policy = "https://example.org/crossmark"
        self.prefix.save()

        self.assertEqual(
            "https://example.org/crossmark",
            CrossRefConfiguration.get_data("10.1590")["crossmark_policy"],
        )

    def test_data_without_depositor_uses_own_fields(self):
        CrossRefConfiguration.objects.create(
            prefix="10.9999", depositor_name="old", registrant="Old registrant"
        )

        data = CrossRefConfiguration.get_data("10.9999")

        self.assertEqual("old", data["depositor_name"])
        self.assertEqual("depositor_email_address", data["depositor_email_address"])
        self.assertEqual("Old registrant", data["registrant"])

    def test_data_of_unknown_prefix(self):
        self.assertEqual(
            "depositor_name", CrossRefConfiguration.get_data("10.0000")["depositor_name"]
        )


class CrossRefConfigurationLevelTest(DOIManagerTestMixin, TestCase):
    def test_level(self):
        self.assertIsNone(self.prefix.level)

        self.add_period(self.journal, self.prefix)
        self.assertEqual(_("Journal"), self.prefix.level)

        self.add_period(self.other_journal, self.prefix)
        self.assertEqual(_("Journal set"), self.prefix.level)


class JournalDOIPrefixTest(DOIManagerTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.new_depositor = DOIDepositor.objects.create(name="Depositor B")
        self.new_prefix = CrossRefConfiguration.objects.create(
            prefix="10.5935", depositor=self.new_depositor
        )
        self.add_period(self.journal, self.prefix, end_date=date(2019, 12, 31))
        self.add_period(self.journal, self.new_prefix, start_date=date(2020, 1, 1))

    def test_get_crossref_configuration_by_date(self):
        self.assertEqual(
            self.prefix,
            JournalDOIPrefix.get_crossref_configuration(self.journal, date(2015, 5, 1)),
        )
        self.assertEqual(
            self.new_prefix,
            JournalDOIPrefix.get_crossref_configuration(self.journal, date(2020, 1, 1)),
        )
        self.assertIsNone(
            JournalDOIPrefix.get_crossref_configuration(
                self.other_journal, date(2020, 1, 1)
            )
        )

    def test_clean_rejects_overlapping_period(self):
        period = JournalDOIPrefix(
            journal=self.journal,
            crossref_configuration=self.new_prefix,
            start_date=date(2019, 6, 1),
        )
        with self.assertRaises(ValidationError):
            period.clean()

    def test_clean_accepts_period_of_other_journal(self):
        period = JournalDOIPrefix(
            journal=self.other_journal,
            crossref_configuration=self.new_prefix,
            start_date=date(2019, 6, 1),
        )
        period.clean()

    def test_clean_rejects_end_before_start(self):
        period = JournalDOIPrefix(
            journal=self.other_journal,
            crossref_configuration=self.new_prefix,
            start_date=date(2019, 6, 1),
            end_date=date(2019, 1, 1),
        )
        with self.assertRaises(ValidationError):
            period.clean()


class PopulateMigrationTest(TestCase):
    def test_populate(self):
        from importlib import import_module

        from django.apps import apps

        migration = import_module(
            "doi_manager.migrations.0005_populate_depositor_and_journal_doi_prefix"
        )
        user = User.objects.create(username="teste", password="teste")
        config_a = CrossRefConfiguration.objects.create(
            prefix="10.1590", depositor_name="dep", registrant="SciELO"
        )
        config_b = CrossRefConfiguration.objects.create(
            prefix="10.4321", depositor_name="dep", registrant="SciELO"
        )
        empty = CrossRefConfiguration.objects.create(prefix="10.0000")
        journal = Journal.objects.create(
            creator=user, title="Journal A", crossref_configuration=config_a
        )

        migration.populate(apps, None)

        config_a.refresh_from_db()
        config_b.refresh_from_db()
        empty.refresh_from_db()
        self.assertEqual(1, DOIDepositor.objects.count())
        self.assertEqual("SciELO", config_a.depositor.name)
        self.assertEqual(config_a.depositor, config_b.depositor)
        self.assertIsNone(empty.depositor)
        period = JournalDOIPrefix.objects.get(journal=journal)
        self.assertEqual(config_a, period.crossref_configuration)
        self.assertIsNone(period.start_date)
        self.assertIsNone(period.end_date)

        # executar novamente não duplica
        migration.populate(apps, None)
        self.assertEqual(1, DOIDepositor.objects.count())
        self.assertEqual(1, JournalDOIPrefix.objects.count())


class CrossrefAccountTest(DOIManagerTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        from doi_manager.models import CrossrefAccount

        self.account = CrossrefAccount.objects.create(
            depositor=self.depositor,
            login="deposit@example.org",
            password_env_var="CROSSREF_TEST_PASSWORD",
        )
        self.account.prefixes.add(self.prefix)
        self.other_prefix = CrossRefConfiguration.objects.create(prefix="10.5935")

    def test_user_can_deposit_only_if_linked_to_account_of_prefix(self):
        from doi_manager.models import CrossrefAccount

        self.assertFalse(CrossrefAccount.user_can_deposit(self.user, self.prefix))

        self.account.users.add(self.user)
        self.assertTrue(CrossrefAccount.user_can_deposit(self.user, self.prefix))
        self.assertFalse(CrossrefAccount.user_can_deposit(self.user, self.other_prefix))

        self.account.is_active = False
        self.account.save()
        self.assertFalse(CrossrefAccount.user_can_deposit(self.user, self.prefix))

    def test_superuser_can_deposit(self):
        from doi_manager.models import CrossrefAccount

        admin = User.objects.create_superuser(
            username="admin", email="admin@example.org", password="admin"
        )
        self.assertTrue(CrossrefAccount.user_can_deposit(admin, self.other_prefix))

    def test_password_comes_from_environment(self):
        from unittest.mock import patch

        with patch.dict("os.environ", {"CROSSREF_TEST_PASSWORD": "secret"}):
            self.assertEqual("secret", self.account.password)
        self.account.password_env_var = None
        with self.assertRaises(CrossrefPasswordError):
            self.account.password
