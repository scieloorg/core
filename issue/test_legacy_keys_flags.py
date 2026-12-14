"""
Flags allow_import_from_am e allow_export_to_am na criação das chaves legadas
(Issue.create_legacy_keys, Article.create_legacy_keys) e na seleção das chaves
legadas para exportação ao ArticleMeta (get_legacy_keys).
"""
from unittest.mock import patch

from django.test import RequestFactory, TestCase

from article.models import AMArticle, Article
from collection.models import Collection
from collection.tasks import task_complete_am_flags
from core.exceptions import LegacyKeysExportNotAllowedError, LegacyKeysNotFoundError
from core.users.models import User
from issue.controller import export_issue_to_articlemeta
from issue.exceptions import IssueLegacyKeyConflictError
from issue.formats.articlemeta_format import ArticlemetaIssueFormatter
from issue.models import AMIssue, Issue
from issue.wagtail_hooks import register_issue_legacy_keys
from journal.models import AMJournal, Journal, SciELOJournal
from tracker.models import UnexpectedEvent


class LegacyKeysFlagsTestMixin:
    def setUp(self):
        self.user = User.objects.create(username="teste", password="teste")
        self.journal = Journal.objects.create(creator=self.user, title="Test Journal")
        self.issue = Issue.create(
            user=self.user,
            journal=self.journal,
            number="2",
            volume="52",
            season=None,
            year="2018",
            month=None,
            supplement=None,
        )

    def add_collection(self, acron3, issn_scielo, platform_status="classic"):
        collection = Collection.objects.create(
            creator=self.user,
            acron3=acron3,
            is_active=True,
            platform_status=platform_status,
        )
        SciELOJournal.objects.create(
            issn_scielo=issn_scielo,
            collection=collection,
            journal=self.journal,
            journal_acron="abc",
        )
        return collection


class IssueCreateLegacyKeysFlagsTest(LegacyKeysFlagsTestMixin, TestCase):
    def test_creates_blocked_for_import_in_new_and_migrated_collections(self):
        self.add_collection("new", "1516-635X", platform_status="new")
        self.add_collection("mig", "0034-8910", platform_status="migrated")
        self.add_collection("cla", "0102-311X", platform_status="classic")

        self.issue.create_legacy_keys(self.user)

        am_issues = {
            item.collection.acron3: item for item in self.issue.legacy_issue.all()
        }
        self.assertEqual({"new", "mig"}, set(am_issues))
        for am_issue in am_issues.values():
            self.assertFalse(am_issue.allow_import_from_am)
            self.assertTrue(am_issue.allow_export_to_am)
            self.assertIsNone(am_issue.url)
            self.assertIsNone(am_issue.data)

    def test_links_existing_am_issue_without_changing_flags(self):
        collection = self.add_collection("new", "1516-635X", platform_status="new")
        self.issue.issue_pid_suffix = "0002"
        self.issue.save()
        am_issue = AMIssue.objects.create(
            pid="1516-635X20180002",
            collection=collection,
            creator=self.user,
            data={"issue": {}},
        )

        self.issue.create_legacy_keys(self.user)

        am_issue.refresh_from_db()
        self.assertEqual(self.issue, am_issue.new_record)
        self.assertIsNone(am_issue.allow_import_from_am)
        self.assertEqual(1, AMIssue.objects.count())

    def test_does_not_take_am_issue_of_another_issue(self):
        collection = self.add_collection("new", "1516-635X", platform_status="new")
        other = Issue.create(
            user=self.user,
            journal=self.journal,
            number="3",
            volume="52",
            season=None,
            year="2018",
            month=None,
            supplement=None,
        )
        self.issue.issue_pid_suffix = "0002"
        self.issue.save()
        AMIssue.objects.create(
            pid="1516-635X20180002",
            collection=collection,
            creator=self.user,
            new_record=other,
        )

        with self.assertRaises(IssueLegacyKeyConflictError) as ctx:
            self.issue.create_legacy_keys(self.user)

        self.assertEqual(
            [{"collection": "new", "pid": "1516-635X20180002", "issue_id": other.id}],
            ctx.exception.conflicts,
        )
        self.assertFalse(self.issue.legacy_issue.exists())
        self.assertEqual(1, other.legacy_issue.count())


class IssueGetLegacyKeysForExportTest(LegacyKeysFlagsTestMixin, TestCase):
    def test_excludes_am_issue_not_allowed_to_export(self):
        scl = self.add_collection("scl", "0034-8910")
        spa = self.add_collection("spa", "0034-8910")
        for collection, allow in ((scl, True), (spa, False)):
            self.issue.add_am_issue(
                self.user,
                AMIssue.objects.create(
                    pid="0034-891020180002",
                    collection=collection,
                    creator=self.user,
                    allow_export_to_am=allow,
                ),
            )

        all_keys = self.issue.get_legacy_keys()
        export_keys = self.issue.get_legacy_keys(allow_export_to_am=True)

        self.assertEqual(
            {"scl", "spa"}, {item["collection_acron3"] for item in all_keys}
        )
        self.assertEqual(
            ["scl"], [item["collection_acron3"] for item in export_keys]
        )


    def test_raises_without_legacy_keys(self):
        self.add_collection("scl", "0034-8910")
        with self.assertRaises(LegacyKeysNotFoundError):
            self.issue.get_legacy_keys()

    def test_raises_if_export_of_all_legacy_keys_is_blocked(self):
        collection = self.add_collection("scl", "0034-8910")
        self.issue.add_am_issue(
            self.user,
            AMIssue.objects.create(
                pid="0034-891020180002",
                collection=collection,
                creator=self.user,
                allow_export_to_am=False,
            ),
        )
        self.assertEqual(1, len(self.issue.get_legacy_keys()))
        with self.assertRaises(LegacyKeysExportNotAllowedError):
            self.issue.get_legacy_keys(allow_export_to_am=True)

    @patch("issue.controller.write_item")
    def test_export_without_legacy_keys_registers_one_error(self, mock_write_item):
        self.add_collection("scl", "0034-8910")

        export_issue_to_articlemeta(self.user, self.issue, force_update=True)

        mock_write_item.assert_not_called()
        self.assertEqual(1, UnexpectedEvent.objects.count())

    @patch("issue.controller.write_item")
    def test_export_blocked_does_not_write_nor_register_error(self, mock_write_item):
        collection = self.add_collection("scl", "0034-8910")
        self.issue.add_am_issue(
            self.user,
            AMIssue.objects.create(
                pid="0034-891020180002",
                collection=collection,
                creator=self.user,
                allow_export_to_am=False,
            ),
        )

        export_issue_to_articlemeta(self.user, self.issue, force_update=True)

        mock_write_item.assert_not_called()
        self.assertFalse(UnexpectedEvent.objects.exists())


class JournalGetLegacyKeysForExportTest(LegacyKeysFlagsTestMixin, TestCase):
    def test_excludes_collection_with_am_journal_not_allowed_to_export(self):
        scl = self.add_collection("scl", "0034-8910")
        self.add_collection("spa", "0034-8910")
        # periódico sem AMJournal (criado no core) pode ser exportado
        self.add_collection("new", "1516-635X", platform_status="new")
        AMJournal.objects.create(
            pid="0034-8910",
            collection=scl,
            creator=self.user,
            allow_export_to_am=False,
        )

        export_keys = self.journal.get_legacy_keys(allow_export_to_am=True)
        all_keys = self.journal.get_legacy_keys()
        with self.assertRaises(LegacyKeysExportNotAllowedError):
            self.journal.get_legacy_keys(["scl"], allow_export_to_am=True)
        with self.assertRaises(LegacyKeysNotFoundError):
            self.journal.get_legacy_keys(["xyz"])

        self.assertEqual(
            {"spa", "new"}, {item["collection_acron"] for item in export_keys}
        )
        self.assertEqual(
            {"scl", "spa", "new"}, {item["collection_acron"] for item in all_keys}
        )


class ArticleCreateLegacyKeysFlagsTest(LegacyKeysFlagsTestMixin, TestCase):
    def create_article(self, pid_v2):
        return Article.objects.create(
            pid_v2=pid_v2,
            issue=self.issue,
            journal=self.journal,
            creator=self.user,
        )

    def test_am_article_inherits_flags_of_am_issue(self):
        scl = self.add_collection("scl", "0034-8910")
        spa = self.add_collection("spa", "0034-8910", platform_status="new")
        for collection, allow_import in ((scl, True), (spa, False)):
            self.issue.add_am_issue(
                self.user,
                AMIssue.objects.create(
                    pid="0034-891020180002",
                    collection=collection,
                    creator=self.user,
                    allow_import_from_am=allow_import,
                    allow_export_to_am=not allow_import,
                ),
            )
        article = self.create_article("S0034-89102018000200001")

        article.create_legacy_keys(self.user)

        self.assertEqual(
            {"scl": (True, False), "spa": (False, True)},
            {
                acron: (allow_import, allow_export)
                for acron, allow_import, allow_export in article.legacy_article.values_list(
                    "collection__acron3", "allow_import_from_am", "allow_export_to_am"
                )
            },
        )

    def test_get_legacy_keys_for_export(self):
        scl = self.add_collection("scl", "0034-8910")
        spa = self.add_collection("spa", "0034-8910")
        article = self.create_article("S0034-89102018000200001")
        for collection, allow in ((scl, False), (spa, True)):
            AMArticle.objects.create(
                pid="S0034-89102018000200001",
                collection=collection,
                creator=self.user,
                new_record=article,
                allow_export_to_am=allow,
            )

        export_keys = article.get_legacy_keys(allow_export_to_am=True)

        self.assertEqual(
            ["spa"], [item["collection_acron3"] for item in export_keys]
        )


class CompleteAMFlagsTest(LegacyKeysFlagsTestMixin, TestCase):
    def test_completes_flags_by_collection_platform_status(self):
        expected = {
            # platform_status: (allow_import_from_am, allow_export_to_am)
            "new": (False, True),
            "classic": (True, False),
            "migrating": (True, False),
            "migrated": (True, False),
        }
        issns = {
            "new": "1516-635X",
            "classic": "0034-8910",
            "migrating": "0102-311X",
            "migrated": "0036-3634",
        }
        for platform_status, issn in issns.items():
            collection = self.add_collection(
                platform_status, issn, platform_status=platform_status
            )
            # valores iniciais diferentes do esperado
            allow_import, allow_export = expected[platform_status]
            flags = dict(
                creator=self.user,
                collection=collection,
                allow_import_from_am=True,
                allow_export_to_am=not allow_export,
            )
            AMJournal.objects.create(pid=issn, **flags)
            AMIssue.objects.create(pid=f"{issn}20180002", **flags)
            AMArticle.objects.create(pid=f"S{issn}2018000200001", **flags)

        result = task_complete_am_flags.run(user_id=self.user.id)

        self.assertEqual(
            {"new": 1, "others": 3}, result["AMIssue"]
        )
        for model in (AMJournal, AMIssue, AMArticle):
            for platform_status in issns:
                with self.subTest(model=model.__name__, platform_status=platform_status):
                    obj = model.objects.get(
                        collection__platform_status=platform_status
                    )
                    self.assertEqual(
                        expected[platform_status],
                        (obj.allow_import_from_am, obj.allow_export_to_am),
                    )

    def test_preserves_records_managed_in_core(self):
        collection = self.add_collection("mig", "0034-8910", platform_status="migrated")
        am_issue = AMIssue.objects.create(
            pid="0034-891020180002",
            collection=collection,
            creator=self.user,
            allow_import_from_am=False,
            allow_export_to_am=True,
        )

        self.assertEqual(
            {"new": 0, "others": 0}, AMIssue.complete_am_flags(self.user)
        )
        am_issue.refresh_from_db()
        self.assertFalse(am_issue.allow_import_from_am)
        self.assertTrue(am_issue.allow_export_to_am)

    def test_restricts_to_collection_acron_list(self):
        scl = self.add_collection("scl", "0034-8910")
        spa = self.add_collection("spa", "0034-8910")
        for collection in (scl, spa):
            AMIssue.objects.create(
                pid="0034-891020180002",
                collection=collection,
                creator=self.user,
                allow_import_from_am=True,
                allow_export_to_am=True,
            )

        AMIssue.complete_am_flags(self.user, collection_acron_list=["scl"])

        self.assertEqual(
            {"scl": (True, False), "spa": (True, True)},
            {
                item.collection.acron3: (
                    item.allow_import_from_am,
                    item.allow_export_to_am,
                )
                for item in AMIssue.objects.all()
            },
        )


class IssueManagedInCoreTest(LegacyKeysFlagsTestMixin, TestCase):
    """Issue criado ou editado no core inverte as flags de seus AMIssue"""

    def add_am_issue(self, collection):
        am_issue = AMIssue.create_or_update(
            "0034-891020180002",
            collection,
            data={"issue": {}},
            user=self.user,
            url="https://articlemeta.scielo.org/api/v1/issue?code=0034-891020180002",
        )
        self.issue.add_am_issue(self.user, am_issue)
        return am_issue

    def test_mark_legacy_keys_as_managed_in_core(self):
        am_issue = self.add_am_issue(self.add_collection("scl", "0034-8910"))
        self.assertTrue(am_issue.allow_import_from_am)
        self.assertFalse(am_issue.allow_export_to_am)

        self.assertEqual(1, self.issue.mark_legacy_keys_as_managed_in_core(self.user))

        am_issue.refresh_from_db()
        self.assertFalse(am_issue.allow_import_from_am)
        self.assertTrue(am_issue.allow_export_to_am)

    def test_import_after_edition_in_core_does_not_revert(self):
        collection = self.add_collection("scl", "0034-8910")
        am_issue = self.add_am_issue(collection)
        self.issue.mark_legacy_keys_as_managed_in_core(self.user)

        AMIssue.create_or_update(
            am_issue.pid, collection, data={"issue": {"new": 1}}, user=self.user,
            force_update=True,
        )

        am_issue.refresh_from_db()
        self.assertFalse(am_issue.allow_import_from_am)
        self.assertTrue(am_issue.allow_export_to_am)
        self.assertEqual({"issue": {}}, am_issue.data)

    def test_register_issue_legacy_keys_from_form(self):
        classic = self.add_collection("scl", "0034-8910")
        self.add_collection("new", "1516-635X", platform_status="new")
        am_issue = self.add_am_issue(classic)
        request = RequestFactory().post("/")
        request.user = self.user

        register_issue_legacy_keys(request, self.issue)

        self.assertEqual(
            {"scl": (False, True), "new": (False, True)},
            {
                item.collection.acron3: (
                    item.allow_import_from_am,
                    item.allow_export_to_am,
                )
                for item in self.issue.legacy_issue.all()
            },
        )

    def test_articlemeta_format_uses_am_issue_pid(self):
        # ano alterado depois do registro do AMIssue: a exportação usa o PID
        # registrado, e não um PID montado com o ano atual
        collection = self.add_collection("new", "1516-635X", platform_status="new")
        self.issue.create_legacy_keys(self.user)
        pid = self.issue.legacy_issue.get(collection=collection).pid
        self.issue.year = str(int(self.issue.year) + 1)
        self.issue.save()

        formatter = ArticlemetaIssueFormatter(self.issue, "new")
        formatter._format_code()

        self.assertEqual(pid, formatter.result["code"])
        self.assertEqual(pid, formatter.result["issue"]["code"])


class IssueCompleteLegacyKeysTest(LegacyKeysFlagsTestMixin, TestCase):
    def test_links_existing_am_issue_by_pid(self):
        collection = self.add_collection("scl", "0034-8910")
        am_issue = AMIssue.objects.create(
            pid="0034-891020180002",
            collection=collection,
            creator=self.user,
            allow_import_from_am=True,
        )

        result = self.issue.complete_legacy_keys(self.user)

        am_issue.refresh_from_db()
        self.assertEqual(self.issue, am_issue.new_record)
        self.assertTrue(am_issue.allow_import_from_am)
        self.assertEqual([{"collection": "scl", "pid": "0034-891020180002"}], result["linked"])
        self.assertEqual(1, AMIssue.objects.count())

    def test_links_existing_am_issue_by_data_when_pid_suffix_differs(self):
        collection = self.add_collection("scl", "0034-8910")
        am_issue = AMIssue.objects.create(
            pid="0034-891020180050",
            collection=collection,
            creator=self.user,
            data={"issue": {"v31": [{"_": "52"}], "v32": [{"_": "2"}]}},
        )

        with patch.object(Issue, "_matches_am_issue_data", return_value=True):
            result = self.issue.complete_legacy_keys(self.user)

        am_issue.refresh_from_db()
        self.assertEqual(self.issue, am_issue.new_record)
        self.assertEqual("0034-891020180050", result["linked"][0]["pid"])

    def test_does_not_link_am_issue_with_other_data(self):
        collection = self.add_collection("scl", "0034-8910")
        am_issue = AMIssue.objects.create(
            pid="0034-891020180050",
            collection=collection,
            creator=self.user,
            data={"issue": {}},
        )

        with patch.object(Issue, "_matches_am_issue_data", return_value=False):
            result = self.issue.complete_legacy_keys(self.user)

        am_issue.refresh_from_db()
        self.assertIsNone(am_issue.new_record)
        self.assertEqual(
            [{"collection": "scl", "pid": "0034-891020180002"}], result["not_found"]
        )

    def test_creates_am_issue_only_in_new_collection(self):
        self.add_collection("new", "1516-635X", platform_status="new")
        self.add_collection("mig", "0034-8910", platform_status="migrated")

        result = self.issue.complete_legacy_keys(self.user)

        self.assertEqual(
            [{"collection": "new", "pid": "1516-635X20180002"}], result["created"]
        )
        self.assertEqual(
            [{"collection": "mig", "pid": "0034-891020180002"}], result["not_found"]
        )
        am_issue = self.issue.legacy_issue.get()
        self.assertEqual("new", am_issue.collection.acron3)
        self.assertFalse(am_issue.allow_import_from_am)
        self.assertTrue(am_issue.allow_export_to_am)

    def test_reports_conflict_with_am_issue_of_another_issue(self):
        collection = self.add_collection("new", "1516-635X", platform_status="new")
        other = Issue.create(
            user=self.user, journal=self.journal, number="3", volume="52",
            season=None, year="2018", month=None, supplement=None,
        )
        AMIssue.objects.create(
            pid="1516-635X20180002", collection=collection,
            creator=self.user, new_record=other,
        )

        result = self.issue.complete_legacy_keys(self.user)

        self.assertEqual(
            [{"collection": "new", "pid": "1516-635X20180002", "issue_id": other.id}],
            result["conflicts"],
        )
        self.assertFalse(self.issue.legacy_issue.exists())

    def test_matches_am_issue_data(self):
        am_issue = AMIssue(pid="0034-891020180050")
        with patch(
            "issue.articlemeta.loader.get_issue_data_from_am_issue",
            return_value={"volume": "52", "number": "2", "supplement": None},
        ):
            self.assertTrue(self.issue._matches_am_issue_data(am_issue))
        with patch(
            "issue.articlemeta.loader.get_issue_data_from_am_issue",
            return_value={"volume": "52", "number": "3", "supplement": None},
        ):
            self.assertFalse(self.issue._matches_am_issue_data(am_issue))


class TaskCompleteIssueLegacyKeysTest(LegacyKeysFlagsTestMixin, TestCase):
    def test_task(self):
        from issue.tasks import task_complete_issue_legacy_keys

        new = self.add_collection("new", "1516-635X", platform_status="new")
        scl = self.add_collection("scl", "0034-8910")
        am_issue = AMIssue.objects.create(
            pid="0034-891020180002", collection=scl, creator=self.user,
        )

        stats = task_complete_issue_legacy_keys.run(user_id=self.user.id)

        self.assertEqual(1, stats["processed"])
        self.assertEqual(1, stats["linked"])
        self.assertEqual(1, stats["created"])
        self.assertEqual(0, stats["errors"])
        am_issue.refresh_from_db()
        self.assertEqual(self.issue, am_issue.new_record)
        self.assertTrue(self.issue.legacy_issue.filter(collection=new).exists())

        # segunda execução: Issue já completo não é processado
        stats = task_complete_issue_legacy_keys.run(user_id=self.user.id)
        self.assertEqual(0, stats["processed"])

    def test_task_filters_collections(self):
        from issue.tasks import task_complete_issue_legacy_keys

        self.add_collection("new", "1516-635X", platform_status="new")
        self.add_collection("nw2", "0034-8910", platform_status="new")

        stats = task_complete_issue_legacy_keys.run(
            user_id=self.user.id, collection_acron_list=["nw2"]
        )

        self.assertEqual(1, stats["created"])
        self.assertEqual(
            ["nw2"],
            list(self.issue.legacy_issue.values_list("collection__acron3", flat=True)),
        )

    def test_task_counts_conflicts_without_errors(self):
        from issue.tasks import task_complete_issue_legacy_keys

        collection = self.add_collection("new", "1516-635X", platform_status="new")
        other = Issue.create(
            user=self.user, journal=self.journal, number="3", volume="52",
            season=None, year="2018", month=None, supplement=None,
        )
        self.issue.issue_pid_suffix = "0002"
        self.issue.save()
        AMIssue.objects.create(
            pid="1516-635X20180002",
            collection=collection, creator=self.user, new_record=other,
        )

        with patch("issue.tasks.UnexpectedEvent.create") as create_event:
            stats = task_complete_issue_legacy_keys.run(
                user_id=self.user.id, year=self.issue.year
            )

        self.assertEqual(1, stats["conflicts"])
        self.assertEqual(0, stats["errors"])
        self.assertIsInstance(
            create_event.call_args.kwargs["exception"], IssueLegacyKeyConflictError
        )
