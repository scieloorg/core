import json
from unittest.mock import patch

from django.contrib.messages import get_messages
from django.test import TestCase
from django.urls import reverse
from wagtail.admin.panels import get_edit_handler
from wagtail.models import ModelLogEntry

from collection.models import Collection
from core.users.models import User
from issue.models import Issue
from journal.models import Journal, JournalHistory, OfficialJournal, SciELOJournal


def empty_formsets(model, **data):
    """Dados de POST com os management forms de todos os inlines vazios."""
    form_class = get_edit_handler(model).get_form_class()
    for prefix in form_class.formsets:
        data[f"{prefix}-TOTAL_FORMS"] = data.get(f"{prefix}-TOTAL_FORMS", "0")
        data[f"{prefix}-INITIAL_FORMS"] = data.get(f"{prefix}-INITIAL_FORMS", "0")
    return data


class CommonControlFieldViewsTestCase(TestCase):
    """
    As views de snippet gravam creator/updated_by sem perder o comportamento
    padrão do Wagtail (histórico, mensagem de sucesso).
    """

    def setUp(self):
        self.user = User.objects.create_superuser(username="adm", password="x")
        self.client.force_login(self.user)
        self.collection = Collection.objects.create(creator=self.user, acron3="scl")
        self.journal = Journal.objects.create(
            creator=self.user,
            title="Revista Teste",
            official=OfficialJournal.objects.create(
                creator=self.user, issn_electronic="0000-0002"
            ),
        )

    def scielo_journal_data(self, **extra):
        return empty_formsets(
            SciELOJournal,
            journal=json.dumps({"pk": self.journal.pk}),
            collection=json.dumps({"pk": self.collection.pk}),
            journal_acron="rt",
            status="C",
            **{
                "journal_history-TOTAL_FORMS": "1",
                "journal_history-0-year": "2020",
                "journal_history-0-event_type": "ADMITTED",
            },
            **extra,
        )

    def test_create_sets_creator_and_keeps_wagtail_behavior(self):
        url = reverse("wagtailsnippets_journal_scielojournal:add")
        response = self.client.post(url, self.scielo_journal_data())

        self.assertEqual(302, response.status_code)
        obj = SciELOJournal.objects.get()
        self.assertEqual(self.user, obj.creator)
        self.assertTrue(
            ModelLogEntry.objects.filter(
                object_id=str(obj.pk), action="wagtail.create"
            ).exists()
        )
        self.assertTrue(list(get_messages(response.wsgi_request)))

    def test_edit_sets_updated_by(self):
        other = User.objects.create(username="outro")
        obj = SciELOJournal.objects.create(
            creator=other,
            journal=self.journal,
            collection=self.collection,
            journal_acron="rt",
            issn_scielo="0000-0002",
        )
        history = JournalHistory.objects.create(
            scielo_journal=obj, year="2020", event_type="ADMITTED"
        )
        url = reverse("wagtailsnippets_journal_scielojournal:edit", args=[obj.pk])
        data = self.scielo_journal_data(
            **{
                "journal_history-INITIAL_FORMS": "1",
                "journal_history-0-id": str(history.pk),
            }
        )
        response = self.client.post(url, data)

        self.assertEqual(302, response.status_code)
        obj.refresh_from_db()
        self.assertEqual(other, obj.creator)
        self.assertEqual(self.user, obj.updated_by)
        self.assertTrue(
            ModelLogEntry.objects.filter(
                object_id=str(obj.pk), action="wagtail.edit"
            ).exists()
        )

    @patch("issue.wagtail_hooks.register_issue_legacy_keys")
    def test_issue_create_sets_creator_and_registers_legacy_keys(self, mock_register):
        url = reverse("wagtailsnippets_issue_issue:add")
        data = empty_formsets(
            Issue,
            journal=json.dumps({"pk": self.journal.pk}),
            year="2024",
            volume="1",
        )
        response = self.client.post(url, data)

        self.assertEqual(302, response.status_code)
        issue = Issue.objects.get()
        self.assertEqual(self.user, issue.creator)
        mock_register.assert_called_once()
        self.assertEqual(issue, mock_register.call_args.args[1])
