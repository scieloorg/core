"""
Retomada, a partir do checkpoint gravado no ``TaskTracker``, das execuções que
pararam sem continuação.

- ``resume_execution``: retoma uma execução (botão do Event Tracker);
- ``executions_to_resume``: as que a task periódica
  ``tracker.tasks.task_resume_executions`` retoma.

Uma execução para sem continuação quando é interrompida por um erro (ex.: o
broker ficou fora do ar), quando o worker é terminado à força (o status fica
"started") ou quando o broker perde a mensagem da continuação ("continued").
"""

from datetime import timedelta

from celery import current_app
from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from tracker import choices
from tracker.models import TaskTracker


class NotResumableError(Exception): ...


def _stopped(now):
    """
    Execuções que não estão em andamento. Uma "started" só parou se não é
    atualizada há mais tempo do que o limite de duração da task.
    """
    return Q(
        status__in=(
            choices.TASK_TRACK_STATUS_INTERRUPTED,
            choices.TASK_TRACK_STATUS_CONTINUED,
        )
    ) | Q(
        status=choices.TASK_TRACK_STATUS_STARTED,
        updated__lt=now - timedelta(seconds=settings.RESUMABLE_TASK_TIME_LIMIT),
    )


def resumable_executions():
    """Execuções paradas, com checkpoint e sem continuação iniciada."""
    return TaskTracker.objects.filter(
        _stopped(timezone.now()),
        progress__checkpoint__isnull=False,
        continuations__isnull=True,
    )


def executions_to_resume():
    """
    Execuções a retomar automaticamente. Ficam de fora, para não repetir
    indefinidamente a mesma falha nem refazer trabalho:

    - as que pararam sem avançar desde o checkpoint recebido;
    - as que já têm outra execução mais nova, iniciada à parte;
    - aquelas cuja continuação ainda pode estar na fila;
    - as que passaram do máximo de continuações ou pararam há muitos dias.
    """
    now = timezone.now()
    executions = (
        resumable_executions()
        .filter(
            updated__gte=now - timedelta(days=settings.RESUMABLE_TASK_AUTO_RESUME_DAYS),
            continuation_number__lt=settings.RESUMABLE_TASK_MAX_CONTINUATIONS,
        )
        .exclude(
            status=choices.TASK_TRACK_STATUS_CONTINUED,
            updated__gte=now - timedelta(seconds=settings.RESUMABLE_TASK_LOST_AFTER),
        )
        .select_related("parent")
    )
    return [
        execution
        for execution in executions
        if _has_progressed(execution) and not _is_superseded(execution)
    ]


def _has_progressed(execution):
    return not execution.parent or execution.checkpoint != execution.parent.checkpoint


def _is_superseded(execution):
    return TaskTracker.objects.filter(
        name=execution.name,
        item=execution.item,
        parent__isnull=True,
        created__gt=execution.created,
    ).exists()


def resume_execution(execution):
    """
    Agenda a continuação de ``execution``, com os mesmos parâmetros e a partir
    do seu checkpoint, e retorna o id da task.

    Levanta ``NotResumableError`` se ela não pode ser retomada ou se acabou de
    ser retomada por outra pessoa ou pela task periódica.
    """
    # a mudança de status reserva a execução: só um dos pedidos simultâneos
    # encontra os valores que leu
    reserved = (
        execution.checkpoint
        and resumable_executions()
        .filter(pk=execution.pk, status=execution.status, updated=execution.updated)
        .update(status=choices.TASK_TRACK_STATUS_CONTINUED, updated=timezone.now())
    )
    if not reserved:
        raise NotResumableError(f"Execution {execution.pk} can not be resumed")
    try:
        return current_app.send_task(
            execution.name,
            kwargs={**execution.params, "parent_execution_id": execution.pk},
        ).id
    except Exception:
        TaskTracker.objects.filter(pk=execution.pk).update(
            status=execution.status, updated=execution.updated
        )
        raise
