import json

from django.test import TestCase
from django.urls import reverse

from collection.models import Collection
from core.users.models import User
from journal.models import Journal, OfficialJournal, SciELOJournal


class SciELOJournalFormTestCase(TestCase):
    def setUp(self):
        self.user = User.objects.create_superuser(username="adm", password="x")
        self.scl = Collection.objects.create(creator=self.user, acron3="scl")
        self.arg = Collection.objects.create(creator=self.user, acron3="arg")
        self.journal = Journal.objects.create(
            creator=self.user,
            title="Revista Brasileira de Saúde Pública",
            official=OfficialJournal.objects.create(
                creator=self.user, issn_print="0000-0001", issn_electronic="0000-0002"
            ),
        )
        self.other = Journal.objects.create(creator=self.user, title="Outra")
        self.form_class = SciELOJournal.edit_handler.bind_to_model(
            SciELOJournal
        ).get_form_class()

    def form(self, acron="rbsp", instance=None, collection=None, **extra):
        data = {
            "journal": json.dumps({"pk": self.journal.pk}),
            "collection": json.dumps({"pk": (collection or self.scl).pk}),
            "journal_acron": acron,
            "issn_scielo": "9999-9999",
            "status": "?",
            "journal_history-TOTAL_FORMS": "1",
            "journal_history-INITIAL_FORMS": "0",
            "journal_history-0-year": "2020",
            "journal_history-0-event_type": "ADMITTED",
            **extra,
        }
        return self.form_class(
            data=data, instance=instance or SciELOJournal(), for_user=self.user
        )

    def test_suggest_journal_acron(self):
        self.assertEqual("rbsp", SciELOJournal.suggest_journal_acron(self.journal))
        self.journal.acronym_letters = "RSP"
        self.assertEqual("rsp", SciELOJournal.suggest_journal_acron(self.journal))
        SciELOJournal.objects.create(
            journal=self.journal, collection=self.arg, journal_acron="rsaude"
        )
        self.assertEqual("rsaude", SciELOJournal.suggest_journal_acron(self.journal))

    def test_create_sets_issn_from_journal(self):
        form = self.form(acron=" RBSP ")
        self.assertTrue(form.is_valid(), form.errors)
        obj = form.save_all(self.user)
        self.assertEqual(("0000-0002", "rbsp"), (obj.issn_scielo, obj.journal_acron))

    def test_journal_history_is_required(self):
        form = self.form(**{"journal_history-TOTAL_FORMS": "0"})
        self.assertFalse(form.is_valid())
        self.assertTrue(form.non_field_errors())
        form = self.form(**{"journal_history-0-DELETE": "1"})
        self.assertFalse(form.is_valid())

    def test_duplicated_acron_only_in_same_collection(self):
        SciELOJournal.objects.create(
            journal=self.other, collection=self.arg, journal_acron="rbsp"
        )
        self.assertTrue(self.form().is_valid())
        self.assertIn("journal_acron", self.form(collection=self.arg).errors)

    def test_edit_keeps_issn_and_own_acron(self):
        obj = SciELOJournal.objects.create(
            journal=self.journal, collection=self.scl, journal_acron="rbsp",
            issn_scielo="0000-0001",
        )
        form = self.form(instance=obj)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual("0000-0001", form.save_all(self.user).issn_scielo)

    def test_add_view_and_form_helper(self):
        self.client.force_login(self.user)
        url = reverse("wagtailsnippets_journal_scielojournal:add")
        response = self.client.get(url)
        self.assertContains(response, '<option value="?" selected>')
        self.assertContains(response, "journal/js/scielojournal_form.js")

        SciELOJournal.objects.create(
            journal=self.other, collection=self.scl, journal_acron="rbsp"
        )
        helper = reverse("wagtailsnippets_journal_scielojournal:form_helper")
        data = self.client.get(
            helper, {"journal": self.journal.pk, "collection": self.scl.pk}
        ).json()
        self.assertEqual("0000-0002", data["issn_scielo"])
        self.assertEqual("rbsp", data["suggested_acron"])
        self.assertTrue(data["message"])
