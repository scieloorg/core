"""
Testes da retomada das execuções paradas: seleção, task periódica e botão do
Event Tracker.
"""

from datetime import timedelta
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from kombu.exceptions import OperationalError

from tracker import choices
from tracker.execution.recovery import (
    NotResumableError,
    executions_to_resume,
    resume_execution,
)
from tracker.models import TaskTracker, UnexpectedEvent
from tracker.tasks import task_resume_executions
from tracker.wagtail_hooks import resume_task_button

SEND_TASK = "tracker.execution.recovery.current_app.send_task"
INTERRUPTED = choices.TASK_TRACK_STATUS_INTERRUPTED
CONTINUED = choices.TASK_TRACK_STATUS_CONTINUED
STARTED = choices.TASK_TRACK_STATUS_STARTED
FINISHED = choices.TASK_TRACK_STATUS_FINISHED


def make_execution(status=INTERRUPTED, page=5, seconds_ago=0, parent=None, item="scl"):
    execution = TaskTracker.create(
        name="app.tasks.x",
        item=item,
        parent=parent,
        detail={"2_params": {"limit": 1}},
    )
    TaskTracker.objects.filter(pk=execution.pk).update(
        status=status,
        progress={"checkpoint": {"page": page}} if page else None,
        updated=timezone.now() - timedelta(seconds=seconds_ago),
    )
    execution.refresh_from_db()
    return execution


@override_settings(
    RESUMABLE_TASK_TIME_LIMIT=100,
    RESUMABLE_TASK_LOST_AFTER=1000,
    RESUMABLE_TASK_AUTO_RESUME_DAYS=2,
    RESUMABLE_TASK_MAX_CONTINUATIONS=3,
)
class ExecutionsToResumeTest(TestCase):
    def assertSelected(self, execution, selected=True):
        self.assertEqual(executions_to_resume(), [execution] if selected else [])

    def test_interrupted(self):
        self.assertSelected(make_execution())

    def test_finished_is_not_resumed(self):
        self.assertSelected(make_execution(FINISHED), False)

    def test_without_checkpoint_is_not_resumed(self):
        self.assertSelected(make_execution(page=None), False)

    def test_running_is_not_resumed(self):
        self.assertSelected(make_execution(STARTED, seconds_ago=50), False)

    def test_worker_killed(self):
        self.assertSelected(make_execution(STARTED, seconds_ago=200))

    def test_continuation_may_be_in_the_queue(self):
        self.assertSelected(make_execution(CONTINUED, seconds_ago=500), False)

    def test_continuation_lost_by_the_broker(self):
        self.assertSelected(make_execution(CONTINUED, seconds_ago=2000))

    def test_already_continued(self):
        parent = make_execution(CONTINUED, seconds_ago=2000)
        make_execution(STARTED, parent=parent)
        self.assertEqual(executions_to_resume(), [])

    def test_stopped_without_progress_is_not_repeated(self):
        parent = make_execution(CONTINUED, page=5)
        make_execution(page=5, parent=parent)
        self.assertEqual(executions_to_resume(), [])

    def test_stopped_after_progress(self):
        parent = make_execution(CONTINUED, page=5)
        self.assertSelected(make_execution(page=6, parent=parent))

    def test_superseded_by_a_newer_execution(self):
        make_execution()
        make_execution(STARTED)
        self.assertEqual(executions_to_resume(), [])

    def test_newer_execution_of_another_item_does_not_matter(self):
        execution = make_execution()
        make_execution(STARTED, item="mex")
        self.assertSelected(execution)

    def test_old_execution_is_only_resumed_manually(self):
        execution = make_execution(seconds_ago=3 * 86400)
        self.assertSelected(execution, False)
        with patch(SEND_TASK):
            resume_execution(execution)

    def test_maximum_of_continuations(self):
        execution = make_execution()
        TaskTracker.objects.update(continuation_number=3)
        self.assertSelected(execution, False)


class ResumeExecutionTest(TestCase):
    def test_sends_the_same_params_without_the_checkpoint(self):
        execution = make_execution()
        with patch(SEND_TASK) as mock_send:
            resume_execution(execution)
        mock_send.assert_called_once_with(
            "app.tasks.x", kwargs={"limit": 1, "parent_execution_id": execution.pk}
        )
        execution.refresh_from_db()
        self.assertEqual(execution.status, CONTINUED)
        self.assertEqual(execution.checkpoint, {"page": 5})

    def test_simultaneous_requests_send_only_once(self):
        first = make_execution()
        second = TaskTracker.objects.get(pk=first.pk)
        with patch(SEND_TASK) as mock_send:
            resume_execution(first)
            with self.assertRaises(NotResumableError):
                resume_execution(second)
        mock_send.assert_called_once()

    def test_send_failure_keeps_it_resumable(self):
        execution = make_execution()
        with patch(SEND_TASK, side_effect=OperationalError("down")):
            with self.assertRaises(OperationalError):
                resume_execution(execution)
        execution.refresh_from_db()
        self.assertEqual(execution.status, INTERRUPTED)
        self.assertEqual(executions_to_resume(), [execution])


class TaskResumeExecutionsTest(TestCase):
    def test_failure_in_one_does_not_stop_the_others(self):
        make_execution(item="scl")
        make_execution(item="mex")
        with patch(
            SEND_TASK, side_effect=[OperationalError("down"), MagicMock()]
        ) as send:
            task_resume_executions()
        self.assertEqual(send.call_count, 2)
        self.assertEqual(UnexpectedEvent.objects.count(), 1)


class ResumeTaskViewTest(TestCase):
    def setUp(self):
        User = get_user_model()
        self.admin = User.objects.create_superuser("adm", "adm@example.org", "x")
        self.client.force_login(self.admin)
        self.execution = make_execution()
        self.url = reverse("tracker_resume_task", args=[self.execution.pk])

    def test_get_asks_for_confirmation_and_changes_nothing(self):
        with patch(SEND_TASK) as mock_send:
            response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.url)
        mock_send.assert_not_called()

    def test_post_resumes_and_goes_back_to_the_list(self):
        with patch(SEND_TASK) as mock_send:
            response = self.client.post(self.url, follow=True)
        mock_send.assert_called_once()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context["messages"]), 1)

    def test_post_with_the_broker_down_shows_a_message(self):
        with patch(SEND_TASK, side_effect=OperationalError("down")):
            response = self.client.post(self.url, follow=True)
        self.assertEqual(response.status_code, 200)
        self.execution.refresh_from_db()
        self.assertEqual(self.execution.status, INTERRUPTED)

    def test_user_without_permission_can_not_resume(self):
        user = get_user_model().objects.create_user("u", "u@example.org", "x")
        self.client.force_login(user)
        with patch(SEND_TASK) as mock_send:
            self.client.post(self.url)
        mock_send.assert_not_called()
        self.assertEqual(list(resume_task_button(self.execution, user)), [])

    def test_button_only_for_resumable_executions(self):
        response = self.client.get(reverse("wagtailsnippets_tracker_tasktracker:list"))
        self.assertContains(response, self.url)
        finished = make_execution(FINISHED)
        self.assertEqual(list(resume_task_button(finished, self.admin)), [])
