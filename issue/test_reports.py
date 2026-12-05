"""
Relatório dos Issue sem chaves legadas (IssuesWithoutLegacyKeysReportView)
"""
from django.test import TestCase
from django.urls import reverse

from core.users.models import User
from issue.models import AMIssue, Issue
from issue.test_legacy_keys_flags import LegacyKeysFlagsTestMixin


class IssuesWithoutLegacyKeysReportTest(LegacyKeysFlagsTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.scl = self.add_collection("scl", "0034-8910")
        self.new = self.add_collection("new", "1516-635X", platform_status="new")
        # self.issue (2018, v52n2) fica sem AMIssue
        self.linked = Issue.create(
            user=self.user,
            journal=self.journal,
            number="3",
            volume="52",
            season=None,
            year="2018",
            month=None,
            supplement=None,
        )
        AMIssue.objects.create(
            pid="0034-891020180003",
            collection=self.scl,
            creator=self.user,
            new_record=self.linked,
        )
        self.other_year = Issue.create(
            user=self.user,
            journal=self.journal,
            number="1",
            volume="53",
            season=None,
            year="2019",
            month=None,
            supplement=None,
        )
        self.admin = User.objects.create_superuser(
            username="admin", email="admin@example.org", password="admin"
        )
        self.client.force_login(self.admin)
        self.url = reverse("issue_reports:issues_without_legacy_keys")

    def get_issue_ids(self, response):
        return {issue.id for issue in response.context["object_list"]}

    def test_lists_only_issues_without_am_issue(self):
        response = self.client.get(self.url)

        self.assertEqual(200, response.status_code)
        self.assertEqual(
            {self.issue.id, self.other_year.id}, self.get_issue_ids(response)
        )
        issue = next(
            item for item in response.context["object_list"] if item.id == self.issue.id
        )
        self.assertEqual("new, scl", issue.journal_collections)
        self.assertContains(
            response, reverse("wagtailsnippets_issue_issue:edit", args=[self.issue.id])
        )

    def test_filters_by_year(self):
        response = self.client.get(self.url, {"year": "2019"})

        self.assertEqual({self.other_year.id}, self.get_issue_ids(response))

    def add_complete_issue(self):
        complete = Issue.create(
            user=self.user,
            journal=self.journal,
            number="4",
            volume="52",
            season=None,
            year="2018",
            month=None,
            supplement=None,
        )
        for collection, pid in (
            (self.scl, "0034-891020180004"),
            (self.new, "1516-635X20180004"),
        ):
            AMIssue.objects.create(
                pid=pid, collection=collection, creator=self.user, new_record=complete,
            )
        return complete

    def test_situation_partial(self):
        self.add_complete_issue()

        response = self.client.get(self.url, {"situation": "partial"})

        self.assertEqual({self.linked.id}, self.get_issue_ids(response))
        issue = response.context["object_list"][0]
        self.assertEqual("new, scl", issue.journal_collections)
        self.assertEqual("scl", issue.legacy_collections)
        self.assertEqual("new", issue.missing_collections)

    def test_situation_all(self):
        self.add_complete_issue()

        response = self.client.get(self.url, {"situation": "all"})

        self.assertEqual(
            {self.issue.id, self.other_year.id, self.linked.id},
            self.get_issue_ids(response),
        )

    def test_situation_none_is_default(self):
        response = self.client.get(self.url, {"situation": "none"})
        default = self.client.get(self.url)

        self.assertEqual(
            self.get_issue_ids(default), self.get_issue_ids(response)
        )

    def test_export_csv_partial_has_missing_collections(self):
        response = self.client.get(self.url, {"situation": "partial", "export": "csv"})

        content = b"".join(response.streaming_content).decode("utf-8")
        lines = content.strip().splitlines()
        self.assertEqual(2, len(lines))
        self.assertIn("Collections without legacy key", lines[0])
        self.assertIn("new", lines[1])

    def test_filters_by_collection(self):
        other_journal = self.journal.__class__.objects.create(
            creator=self.user, title="Other Journal"
        )
        Issue.create(
            user=self.user,
            journal=other_journal,
            number="1",
            volume="1",
            season=None,
            year="2020",
            month=None,
            supplement=None,
        )

        response = self.client.get(self.url, {"collection": self.scl.id})

        self.assertEqual(
            {self.issue.id, self.other_year.id}, self.get_issue_ids(response)
        )

    def test_export_csv(self):
        response = self.client.get(self.url, {"export": "csv"})

        self.assertEqual(200, response.status_code)
        content = b"".join(response.streaming_content).decode("utf-8")
        lines = content.strip().splitlines()
        self.assertEqual(3, len(lines))
        self.assertIn("new, scl", content)

    def test_requires_issue_permission(self):
        user = User.objects.create_user(username="sem_permissao", password="x")
        self.client.force_login(user)

        response = self.client.get(self.url)

        self.assertNotEqual(200, response.status_code)
