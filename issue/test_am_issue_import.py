"""
Garante que a importação de dados do ArticleMeta completa url, data e
processing_date de AMIssue já registrado sem esses dados (por exemplo,
AMIssue criado como chave legada, sem coleta), exceto quando o AMIssue não
aceita dados do ArticleMeta (allow_import_from_am=False).
"""
from unittest.mock import patch

from django.test import TestCase

from collection.models import Collection
from core.users.models import User
from issue.articlemeta import loader
from issue.models import AMIssue

PID = "0001-379420180002"
URL = f"https://articlemeta.scielo.org/api/v1/issue?collection=scl&code={PID}"
PROCESSING_DATE = "2026-11-30"
AM_DATA = {"issue": {"v31": [{"_": "52"}], "v32": [{"_": "2"}]}}


class AMIssueImportCompletesUrlAndDataTest(TestCase):
    def setUp(self):
        self.user = User.objects.create(username="teste", password="teste")
        self.collection = Collection.objects.create(
            creator=self.user,
            acron3="scl",
            is_active=True,
            platform_status="classic",
        )

    def create_incomplete_am_issue(self, processing_date=None):
        return AMIssue.objects.create(
            pid=PID,
            collection=self.collection,
            creator=self.user,
            processing_date=processing_date,
        )

    def assert_completed(self, am_issue):
        am_issue.refresh_from_db()
        self.assertEqual(URL, am_issue.url)
        self.assertEqual(AM_DATA, am_issue.data)
        self.assertEqual(PROCESSING_DATE, am_issue.processing_date)
        self.assertEqual("pending", am_issue.status)
        # criado com allow_import_from_am=None (default), que permite importação
        self.assertTrue(am_issue.allow_import_from_am)
        self.assertEqual(1, AMIssue.objects.filter(pid=PID).count())

    def load(self, force_update=False):
        return loader.load_am_issue(
            self.user,
            self.collection,
            URL,
            PID,
            PROCESSING_DATE,
            {"data": AM_DATA, "status": "pending"},
            force_update=force_update,
        )

    def test_load_completes_am_issue_without_url_data_and_processing_date(self):
        am_issue = self.create_incomplete_am_issue()
        self.assertEqual(am_issue.pk, self.load().pk)
        self.assert_completed(am_issue)

    def test_load_completes_am_issue_with_same_processing_date(self):
        # mesmo processing_date não pode impedir completar url e data
        am_issue = self.create_incomplete_am_issue(processing_date=PROCESSING_DATE)
        self.assertEqual(am_issue.pk, self.load().pk)
        self.assert_completed(am_issue)

    def test_load_completes_am_issue_with_url_but_without_data(self):
        am_issue = self.create_incomplete_am_issue(processing_date=PROCESSING_DATE)
        am_issue.url = URL
        am_issue.save()
        self.load()
        self.assert_completed(am_issue)

    def test_load_skips_complete_am_issue_with_same_processing_date(self):
        am_issue = self.create_incomplete_am_issue(processing_date=PROCESSING_DATE)
        am_issue.url = URL
        am_issue.data = {"issue": {"old": True}}
        am_issue.status = "done"
        am_issue.save()
        self.load()
        am_issue.refresh_from_db()
        self.assertEqual({"issue": {"old": True}}, am_issue.data)
        self.assertEqual("done", am_issue.status)

    @patch("issue.articlemeta.loader.create_issue_from_am_issue")
    @patch("issue.articlemeta.loader.utils.fetch_data", return_value=AM_DATA)
    def test_harvest_and_load_issue_completes_registered_am_issue(
        self, mock_fetch_data, mock_create_issue
    ):
        # fluxo da task task_harvest_and_load_issue (importação do ArticleMeta)
        am_issue = self.create_incomplete_am_issue()
        loader.harvest_and_load_issue(
            self.user, URL, PID, "scl", PROCESSING_DATE, force_update=False
        )
        mock_fetch_data.assert_called_once()
        self.assertEqual(am_issue.pk, mock_create_issue.call_args.args[1].pk)
        self.assert_completed(am_issue)


class AMIssueImportBlockedTest(TestCase):
    """AMIssue com allow_import_from_am=False não recebe dados do ArticleMeta"""

    def setUp(self):
        self.user = User.objects.create(username="teste", password="teste")
        self.collection = Collection.objects.create(
            creator=self.user,
            acron3="scl",
            is_active=True,
            platform_status="new",
        )
        self.am_issue = AMIssue.objects.create(
            pid=PID,
            collection=self.collection,
            creator=self.user,
            allow_import_from_am=False,
        )

    def assert_not_changed(self):
        self.am_issue.refresh_from_db()
        self.assertIsNone(self.am_issue.url)
        self.assertIsNone(self.am_issue.data)
        self.assertIsNone(self.am_issue.processing_date)
        self.assertFalse(self.am_issue.allow_import_from_am)
        self.assertEqual(1, AMIssue.objects.filter(pid=PID).count())

    def test_load_does_not_change_blocked_am_issue(self):
        for force_update in (False, True):
            with self.subTest(force_update=force_update):
                loader.load_am_issue(
                    self.user,
                    self.collection,
                    URL,
                    PID,
                    PROCESSING_DATE,
                    {"data": AM_DATA, "status": "pending"},
                    force_update=force_update,
                )
                self.assert_not_changed()

    @patch("issue.articlemeta.loader.create_issue_from_am_issue")
    @patch("issue.articlemeta.loader.utils.fetch_data", return_value=AM_DATA)
    def test_harvest_and_load_issue_does_not_update_issue(
        self, mock_fetch_data, mock_create_issue
    ):
        loader.harvest_and_load_issue(
            self.user, URL, PID, "scl", PROCESSING_DATE, force_update=True
        )
        mock_create_issue.assert_not_called()
        self.assert_not_changed()

    @patch("issue.articlemeta.loader.utils.fetch_data", return_value=AM_DATA)
    def test_complete_am_issue_does_not_harvest(self, mock_fetch_data):
        with self.assertRaises(ValueError):
            loader.complete_am_issue(self.user, self.am_issue)
        mock_fetch_data.assert_not_called()
        self.assert_not_changed()

    @patch("issue.articlemeta.loader.utils.fetch_data", return_value=AM_DATA)
    def test_unblocked_am_issue_is_completed(self, mock_fetch_data):
        self.am_issue.allow_import_from_am = True
        self.am_issue.save()
        loader.complete_am_issue(self.user, self.am_issue)
        self.am_issue.refresh_from_db()
        self.assertEqual(
            f"https://articlemeta.scielo.org/api/v1/issue?collection=scl&code={PID}",
            self.am_issue.url,
        )
        self.assertEqual(AM_DATA, self.am_issue.data)


class BaseLegacyRecordFlagsTest(TestCase):
    def setUp(self):
        self.user = User.objects.create(username="teste", password="teste")
        self.collection = Collection.objects.create(
            creator=self.user, acron3="scl", is_active=True
        )

    def test_defaults_allow_import_and_block_export(self):
        am_issue = AMIssue.create_or_update(
            PID, self.collection, data=AM_DATA, user=self.user, url=URL
        )
        self.assertTrue(am_issue.allow_import_from_am)
        self.assertFalse(am_issue.allow_export_to_am)

    def test_flags_are_set_on_create(self):
        am_issue = AMIssue.create(
            PID,
            self.collection,
            user=self.user,
            allow_import_from_am=False,
            allow_export_to_am=False,
        )
        self.assertFalse(am_issue.allow_import_from_am)
        self.assertFalse(am_issue.allow_export_to_am)

    def test_import_blocks_export(self):
        AMIssue.objects.create(
            pid=PID,
            collection=self.collection,
            creator=self.user,
            url=URL,
            data=AM_DATA,
            allow_export_to_am=True,
        )
        am_issue = AMIssue.create_or_update(
            PID, self.collection, data={"issue": {}}, user=self.user, url=URL,
            processing_date=PROCESSING_DATE,
        )
        self.assertTrue(am_issue.allow_import_from_am)
        self.assertFalse(am_issue.allow_export_to_am)
        self.assertEqual({"issue": {}}, am_issue.data)

    def test_import_does_not_change_record_managed_in_core(self):
        AMIssue.objects.create(
            pid=PID,
            collection=self.collection,
            creator=self.user,
            allow_import_from_am=False,
            allow_export_to_am=True,
        )
        am_issue = AMIssue.create_or_update(
            PID, self.collection, data=AM_DATA, user=self.user, url=URL,
            processing_date=PROCESSING_DATE, force_update=True,
        )
        am_issue.refresh_from_db()
        self.assertFalse(am_issue.allow_import_from_am)
        self.assertTrue(am_issue.allow_export_to_am)
        self.assertIsNone(am_issue.data)
