"""
Agendamento de task_complete_issue_legacy_keys
"""
from django.test import TestCase
from django_celery_beat.models import PeriodicTask

import issue.tasks  # noqa: F401 (registra as tasks)
from bigbang.tasks_scheduler import schedule_complete_issue_legacy_keys
from config import celery_app


class ScheduleCompleteIssueLegacyKeysTest(TestCase):
    def test_schedule(self):
        schedule_complete_issue_legacy_keys("teste")

        periodic_task = PeriodicTask.objects.get(name="task_complete_issue_legacy_keys")
        self.assertEqual("task_complete_issue_legacy_keys", periodic_task.task)
        # o nome agendado é o nome registrado no celery
        self.assertIn(periodic_task.task, celery_app.tasks)
        self.assertFalse(periodic_task.enabled)
