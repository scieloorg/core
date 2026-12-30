# myproject/celery_signals.py (ou myproject/utils/celery_signals.py)

from celery.signals import worker_process_init, task_prerun, task_postrun
from django.db import close_old_connections
import logging

logger = logging.getLogger(__name__)


def _close_old_connections():
    try:
        close_old_connections()
    except Exception as e:
        logger.error(f"Erro ao fechar conexões de banco de dados após a tarefa Celery: {e}")


@worker_process_init.connect
def close_connections(**kwargs):
    """Fecha conexões quando o worker é iniciado"""
    _close_old_connections()


@task_prerun.connect
@task_postrun.connect
def close_task_connections(task, **kwargs):
    """Tarefas síncronas compartilham a conexão e a transação de quem as chamou."""
    if not task.request.is_eager:
        _close_old_connections()
