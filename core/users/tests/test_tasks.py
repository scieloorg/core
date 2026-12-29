import pytest
from celery.result import EagerResult

from core.users.tasks import get_users_count
from core.users.tests.factories import UserFactory

pytestmark = pytest.mark.django_db


def test_user_count(settings, monkeypatch):
    """A basic test to execute the get_users_count Celery task."""
    # os sinais do Celery chamam close_old_connections, que invalida
    # a conexão dentro da transação de teste
    monkeypatch.setattr("config.celery_signals.close_old_connections", lambda: None)
    UserFactory.create_batch(3)
    settings.CELERY_TASK_ALWAYS_EAGER = True
    task_result = get_users_count.delay()
    assert isinstance(task_result, EagerResult)
    assert task_result.result == 3
