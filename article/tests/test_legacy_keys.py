from django.test import TestCase

from article.exceptions import ArticlePidV2IssuePIDMismatchError
from article.models import AMArticle, Article
from collection.models import Collection
from core.users.models import User
from issue.exceptions import IssueLegacyPIDNotFoundError
from issue.models import AMIssue, Issue
from journal.models import Journal, SciELOJournal


class ArticleCreateLegacyKeysTest(TestCase):
    """O PID do fascículo é exigido somente nas coleções do artigo (pid_v2)"""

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

    def add_issue_pid(self, collection, pid):
        # como na importação do AM
        self.issue.add_am_issue(
            self.user,
            AMIssue.objects.create(pid=pid, collection=collection, creator=self.user),
        )

    def create_article(self, pid_v2):
        return Article.objects.create(
            pid_v2=pid_v2,
            issue=self.issue,
            journal=self.journal,
            creator=self.user,
        )

    def legacy_article(self, article):
        return dict(
            article.legacy_article.values_list("collection__acron3", "pid")
        )

    def test_requires_issue_pid_only_in_article_collection(self):
        scl = self.add_collection("scl", "0034-8910")
        # outra coleção do periódico, com outro ISSN e sem PID do fascículo
        self.add_collection("cla", "0102-311X")
        self.add_issue_pid(scl, "0034-891020180002")
        article = self.create_article("S0034-89102018000200001")

        article.create_legacy_keys(self.user)

        self.assertEqual(
            self.legacy_article(article), {"scl": "S0034-89102018000200001"}
        )

    def test_raises_without_issue_pid_in_article_collection(self):
        self.add_collection("scl", "0034-8910")
        article = self.create_article("S0034-89102018000200001")

        with self.assertRaises(IssueLegacyPIDNotFoundError) as ctx:
            article.create_legacy_keys(self.user)

        self.assertEqual(ctx.exception.collection_acron_list, ["scl"])
        self.assertFalse(article.legacy_article.exists())

    def test_article_in_collections_with_same_issn(self):
        scl = self.add_collection("scl", "0034-8910")
        spa = self.add_collection("spa", "0034-8910")
        self.add_issue_pid(scl, "0034-891020180002")
        self.add_issue_pid(spa, "0034-891020180002")
        article = self.create_article("S0034-89102018000200001")

        article.create_legacy_keys(self.user)

        self.assertEqual(
            self.legacy_article(article),
            {"scl": "S0034-89102018000200001", "spa": "S0034-89102018000200001"},
        )

    def test_raises_if_one_of_article_collections_has_no_issue_pid(self):
        scl = self.add_collection("scl", "0034-8910")
        self.add_collection("spa", "0034-8910")
        self.add_issue_pid(scl, "0034-891020180002")
        article = self.create_article("S0034-89102018000200001")

        with self.assertRaises(IssueLegacyPIDNotFoundError) as ctx:
            article.create_legacy_keys(self.user)

        self.assertEqual(ctx.exception.collection_acron_list, ["spa"])

    def test_raises_if_issue_pid_differs_from_pid_v2(self):
        scl = self.add_collection("scl", "0034-8910")
        self.add_issue_pid(scl, "0034-891020180009")
        article = self.create_article("S0034-89102018000200001")

        with self.assertRaises(ArticlePidV2IssuePIDMismatchError) as ctx:
            article.create_legacy_keys(self.user)

        self.assertEqual(
            ctx.exception.mismatches,
            [{"collection": "scl", "issue_pid": "0034-891020180009"}],
        )
        self.assertFalse(article.legacy_article.exists())

    def test_mismatch_in_one_collection_creates_nothing(self):
        scl = self.add_collection("scl", "0034-8910")
        spa = self.add_collection("spa", "0034-8910")
        self.add_issue_pid(scl, "0034-891020180002")
        self.add_issue_pid(spa, "0034-891020180009")
        article = self.create_article("S0034-89102018000200001")

        with self.assertRaises(ArticlePidV2IssuePIDMismatchError) as ctx:
            article.create_legacy_keys(self.user)

        self.assertEqual(
            ctx.exception.mismatches,
            [{"collection": "spa", "issue_pid": "0034-891020180009"}],
        )
        self.assertFalse(article.legacy_article.exists())

    def test_new_collection_uses_generated_issue_pid(self):
        self.add_collection("new", "1516-635X", platform_status="new")
        article = self.create_article("S1516-635X2018000200001")

        article.create_legacy_keys(self.user)

        self.assertEqual(
            self.legacy_article(article), {"new": "S1516-635X2018000200001"}
        )

    def test_without_pid_v2_does_not_require_issue_pid(self):
        self.add_collection("scl", "0034-8910")
        article = self.create_article(None)

        article.create_legacy_keys(self.user)

        self.assertFalse(article.legacy_article.exists())
        self.assertFalse(AMArticle.objects.exists())
