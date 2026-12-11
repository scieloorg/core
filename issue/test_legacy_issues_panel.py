"""
InlinePanel somente leitura dos AMIssue no Issue (issue.panels) e
agendamento de task_complete_issue_legacy_keys
"""
from config import celery_app
from django.test import RequestFactory, TestCase
from django_celery_beat.models import PeriodicTask
from wagtail.admin.panels import ObjectList

import issue.tasks  # noqa: F401 (registra as tasks)
from bigbang.tasks_scheduler import schedule_complete_issue_legacy_keys
from issue.models import AMIssue, Issue
from issue.panels import legacy_issues_inline_panel
from issue.test_legacy_keys_flags import LegacyKeysFlagsTestMixin


class LegacyIssuesInlinePanelTest(LegacyKeysFlagsTestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.scl = self.add_collection("scl", "0034-8910")
        self.new = self.add_collection("new", "1516-635X", platform_status="new")
        self.am_scl = AMIssue.objects.create(
            pid="0034-891020180002",
            collection=self.scl,
            creator=self.user,
            new_record=self.issue,
        )
        self.am_new = AMIssue.objects.create(
            pid="1516-635X20180002",
            collection=self.new,
            creator=self.user,
            new_record=self.issue,
        )
        self.edit_handler = ObjectList([legacy_issues_inline_panel()]).bind_to_model(
            Issue
        )
        self.form_class = self.edit_handler.get_form_class()
        self.request = RequestFactory().get("/")
        self.request.user = self.user

    def post_data(self, **extra):
        data = {
            "legacy_issue-TOTAL_FORMS": "2",
            "legacy_issue-INITIAL_FORMS": "2",
            "legacy_issue-MIN_NUM_FORMS": "0",
            "legacy_issue-MAX_NUM_FORMS": "1000",
            "legacy_issue-0-id": str(self.am_scl.id),
            "legacy_issue-1-id": str(self.am_new.id),
        }
        data.update(extra)
        return data

    def get_form(self, data=None):
        return self.form_class(data, instance=self.issue, for_user=self.user)

    def test_shows_only_collection_and_pid(self):
        form = self.get_form()
        formset = form.formsets["legacy_issue"]
        self.assertEqual(2, len(formset.forms))
        self.assertEqual(0, formset.extra)
        # collection e pid são read_only: nenhum campo editável além do id
        # e do DELETE (oculto)
        self.assertEqual(
            {"id", "DELETE"}, set(formset.forms[0].fields)
        )

        html = self.edit_handler.get_bound_panel(
            instance=self.issue, form=form, request=self.request
        ).render_html()

        self.assertIn("0034-891020180002", html)
        self.assertIn("1516-635X20180002", html)
        self.assertNotIn("legacy_issue-ADD", html)
        self.assertNotIn("DELETE-button", html)
        self.assertNotIn("new InlinePanel", html)
        self.assertNotIn("allow_import_from_am", html)

    def test_save_does_not_create_change_or_delete(self):
        form = self.get_form(
            self.post_data(
                **{
                    "legacy_issue-TOTAL_FORMS": "3",
                    "legacy_issue-0-DELETE": "on",
                    "legacy_issue-2-id": "",
                }
            )
        )
        self.assertTrue(form.is_valid(), form.errors)
        form.save()

        self.assertEqual(
            {self.am_scl.id, self.am_new.id},
            set(self.issue.legacy_issue.values_list("id", flat=True)),
        )
        self.assertEqual(2, AMIssue.objects.count())

    def test_save_keeps_am_issue_linked_while_form_was_open(self):
        form = self.get_form(self.post_data())
        other = self.add_collection("oth", "0102-311X")
        am_other = AMIssue.objects.create(
            pid="0102-311X20180002",
            collection=other,
            creator=self.user,
            new_record=self.issue,
        )

        self.assertTrue(form.is_valid(), form.errors)
        form.save()

        am_other.refresh_from_db()
        self.assertEqual(self.issue, am_other.new_record)

    def test_save_ignores_am_issue_unlinked_while_form_was_open(self):
        form = self.get_form(self.post_data())
        self.am_new.new_record = None
        self.am_new.save()

        self.assertTrue(form.is_valid(), form.errors)
        form.save()

        self.am_new.refresh_from_db()
        self.assertIsNone(self.am_new.new_record)


    def test_issue_edit_handler_for_update_renders_legacy_issues(self):
        edit_handler = Issue.edit_handler_for_update.bind_to_model(Issue)
        form = edit_handler.get_form_class()(instance=self.issue, for_user=self.user)

        html = edit_handler.get_bound_panel(
            instance=self.issue, form=form, request=self.request
        ).render_html()

        self.assertIn("0034-891020180002", html)
        self.assertIn("1516-635X20180002", html)
        self.assertNotIn("legacy_issue-ADD", html)


class AddAMIssueTest(LegacyKeysFlagsTestMixin, TestCase):
    def test_add_am_issue_persists_link_without_issue_save(self):
        collection = self.add_collection("scl", "0034-8910")
        am_issue = AMIssue.objects.create(
            pid="0034-891020180002", collection=collection, creator=self.user,
        )

        self.assertTrue(self.issue.add_am_issue(self.user, am_issue))

        issue = Issue.objects.get(pk=self.issue.pk)
        self.assertEqual([am_issue], list(issue.legacy_issue.all()))


class ScheduleCompleteIssueLegacyKeysTest(TestCase):
    def test_schedule(self):
        schedule_complete_issue_legacy_keys("teste")

        periodic_task = PeriodicTask.objects.get(name="task_complete_issue_legacy_keys")
        self.assertEqual("task_complete_issue_legacy_keys", periodic_task.task)
        # o nome agendado é o nome registrado no celery
        self.assertIn(periodic_task.task, celery_app.tasks)
        self.assertFalse(periodic_task.enabled)
