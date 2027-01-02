from unittest.mock import Mock, patch

import pytest
from celery.result import EagerResult
from celery.signals import task_postrun, task_prerun

from core.users.tasks import get_users_count
from core.users.tests.factories import UserFactory

pytestmark = pytest.mark.django_db


def test_user_count(settings):
    """A basic test to execute the get_users_count Celery task."""
    UserFactory.create_batch(3)
    settings.CELERY_TASK_ALWAYS_EAGER = True
    task_result = get_users_count.delay()
    assert isinstance(task_result, EagerResult)
    assert task_result.result == 3


@pytest.mark.parametrize("signal", [task_prerun, task_postrun], ids=["pre", "post"])
@pytest.mark.parametrize("is_eager, expected_calls", [(True, 0), (False, 1)])
def test_close_task_connections_only_in_workers(signal, is_eager, expected_calls):
    task = Mock()
    task.request.is_eager = is_eager
    with patch("config.celery_signals.close_old_connections") as close:
        signal.send(sender=task, task=task)
    assert close.call_count == expected_calls
