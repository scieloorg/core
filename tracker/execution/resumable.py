"""
Retomada de tasks longas após interrupção.

- Cada execução trabalha com um orçamento de tempo
  (``RESUMABLE_TASK_TIME_BUDGET``), sempre abaixo do soft time limit
  próprio dessas tasks (``RESUMABLE_TASK_SOFT_TIME_LIMIT``).
- O laço principal percorre uma lista de itens com ``Resumption.each``. Ao
  passar do orçamento, para entre dois itens. Uma task que percorre outra
  coisa (ex.: as páginas de uma coleta) consulta ``should_stop`` entre um
  passo e outro, conta cada passo com ``step`` e informa o seu ponto de
  parada com ``keep``.
- O ponto de parada (``checkpoint``) guarda o que falta: a lista dos itens
  ainda não processados e o estado necessário para continuar. A
  continuação lê o checkpoint e pula a preparação (``pending``), que já
  foi feita; assim também não agenda de novo itens que já estão na fila.
- A continuação é a mesma task, agendada com os mesmos parâmetros mais
  ``parent_execution_id`` (o ``TaskTracker`` da execução que parou, de onde
  ela lê o checkpoint; assim ele fica só no Postgres, sem ocupar o broker).
  O parâmetro ``checkpoint`` serve para informar outro ponto de partida. A
  execução que parou fica com o status "continued".
- Uma execução interrompida pode ser retomada depois, manualmente ou por uma
  task periódica (ver ``tracker.execution.recovery``).
- O ``SoftTimeLimitExceeded`` também gera continuação, a partir do último
  item concluído (o item em curso é refeito).
- Além do orçamento de tempo, a task pode informar outras condições de
  parada com ``stop_when`` (ex.: a fila que ela alimenta está cheia). A
  continuação vai para o fim da fila e só começa quando as mensagens à sua
  frente forem consumidas, sem ocupar um worker durante a espera.
- A continuação é recusada (a execução fica interrompida, com o motivo) se
  o checkpoint não mudou desde o recebido (refazer os mesmos itens não é
  avanço) ou se passou de
  ``RESUMABLE_TASK_MAX_CONTINUATIONS``.
- O checkpoint é gravado no ``TaskTracker.progress`` a cada
  ``RESUMABLE_TASK_PROGRESS_INTERVAL`` itens ou 60 s, para não perder o
  progresso mesmo se o worker for terminado à força.

Uso::

    @celery_app.task(**task_options())
    def task_x(self, ..., checkpoint=None, parent_execution_id=None):
        task_exec, resumption = start_resumable(self, locals(), item=...)
        with resumption.running():
            ids = resumption.pending(select, *args)  # preparação e seleção
            for item_id in resumption.each("pending", ids):
                with task_exec.recording_errors(item=item_id):
                    ...
            resumption.finish()
"""

import copy
import inspect
import time
import uuid
from contextlib import contextmanager

from celery.exceptions import SoftTimeLimitExceeded
from django.conf import settings

from tracker.execution.dispatch import send_waiting_for_broker
from tracker.execution.record import TaskExecution

# parâmetros acrescentados pela continuação; não fazem parte da chamada original
CONTINUATION_PARAMS = ("checkpoint", "parent_execution_id")


class NotProgressingError(Exception): ...


class MaxContinuationsError(Exception): ...


class MissingCheckpointError(Exception): ...


def time_budget():
    """Orçamento de tempo de uma execução, sempre abaixo do soft time limit."""
    return min(
        settings.RESUMABLE_TASK_TIME_BUDGET,
        settings.RESUMABLE_TASK_SOFT_TIME_LIMIT * 0.9,
    )


def task_options():
    """Opções de ``celery_app.task`` das tasks retomáveis."""
    return {
        "bind": True,
        "soft_time_limit": settings.RESUMABLE_TASK_SOFT_TIME_LIMIT,
        "time_limit": settings.RESUMABLE_TASK_TIME_LIMIT,
    }


def call_kwargs(task, local_vars):
    """
    Parâmetros da chamada de ``task``: os da sua assinatura, lidos de
    ``locals()``, sem os da continuação. É uma cópia, porque a task pode
    alterar as listas recebidas e a continuação deve receber os originais.
    """
    return copy.deepcopy(
        {
            name: local_vars[name]
            for name in inspect.signature(task.run).parameters
            if name in local_vars and name not in CONTINUATION_PARAMS
        }
    )


class Resumption:
    """
    Orçamento de tempo, checkpoint e continuação de uma execução.

    ``reraise``: se True, o erro que interrompe a execução (inclusive a
    recusa da continuação) segue adiante depois de registrado.
    """

    SAVE_SECONDS = 60

    def __init__(
        self,
        task_exec,
        task,
        kwargs,
        checkpoint=None,
        clock=time.monotonic,
        reraise=False,
    ):
        self.task_exec = task_exec
        self.task = task
        self.kwargs = {k: v for k, v in kwargs.items() if k not in CONTINUATION_PARAMS}
        self.previous = checkpoint
        self.state = dict(checkpoint or {})
        self.reraise = reraise
        self._clock = clock
        self.deadline = clock() + time_budget()
        self._last_save = clock()
        self.stopped_by = None
        self.ended = False
        # passos concluídos nesta execução
        self.done = 0
        # chave do estado -> [itens, índice do próximo]
        self._cursors = {}
        # chave do estado -> função que devolve o ponto de parada
        self._sources = {}
        # motivo da parada -> (função que diz se é hora de parar, a cada
        # quantos passos consultá-la)
        self._stop_conditions = {}

    @property
    def resuming(self):
        """True se esta execução é a continuação de outra."""
        return self.previous is not None

    @property
    def stopped(self):
        return self.stopped_by is not None

    def should_stop(self):
        """
        True (e a execução fica parada) se passou do orçamento de tempo ou
        se ocorreu uma das condições de ``stop_when``. Estas só valem depois
        de algum passo concluído, para que cada execução sempre avance.
        """
        if self.stopped:
            return True
        if self._clock() > self.deadline:
            self.stopped_by = "time_budget"
        elif self.done:
            self.stopped_by = next(
                (
                    reason
                    for reason, (condition, every) in self._stop_conditions.items()
                    if self.done % every == 0 and condition()
                ),
                None,
            )
        return self.stopped

    def stop_when(self, reason, condition, every=1):
        """
        Se ``condition()`` for True, a execução para por ``reason`` e agenda a
        continuação. É consultada em ``should_stop``, a cada ``every`` passos
        concluídos (aumente se a consulta custar caro, ex.: ao broker).
        """
        self._stop_conditions[reason] = (condition, every)

    def step(self):
        """Conta um passo concluído e grava o progresso, se for a hora."""
        self.done += 1
        self._save_if_due()

    def keep(self, key, get_state):
        """
        ``get_state()`` dá o ponto de parada de ``key``: é chamada a cada
        checkpoint (ex.: ``resumption.keep("harvest", builder.get_checkpoint)``).
        """
        self._sources[key] = get_state

    def pending(self, select, *args, **kwargs):
        """
        Itens a processar: na continuação, os que faltavam no checkpoint;
        senão, os retornados por ``select(*args, **kwargs)`` (a preparação
        e a seleção, que a continuação pula). Atualiza ``total_to_process``.
        """
        if self.resuming:
            items = self.state.get("pending") or []
        else:
            items = list(select(*args, **kwargs))
        self.task_exec.total_to_process = len(items)
        return items

    def each(self, key, items=None):
        """
        Percorre ``items`` (ou, se omitido, ``state[key]``, a lista que veio
        no checkpoint) até o fim ou até passar do orçamento de tempo.

        Enquanto percorre, ``state[key]`` é a lista dos itens que faltam
        (o item em curso incluído). Ao terminar a lista, a chave sai do
        estado. Um item só conta como concluído quando o corpo do laço
        termina (inclusive com ``continue``).
        """
        if items is None:
            items = self.state.get(key) or []
        items = list(items)
        cursor = [items, 0]
        self._cursors[key] = cursor
        while cursor[1] < len(items):
            if self.should_stop():
                return
            yield items[cursor[1]]
            cursor[1] += 1
            self.step()
        del self._cursors[key]
        self.state.pop(key, None)

    def checkpoint(self):
        """Estado para continuar: o que falta de cada laço em curso."""
        checkpoint = dict(self.state)
        for key, get_state in self._sources.items():
            checkpoint[key] = get_state()
        for key, (items, index) in self._cursors.items():
            checkpoint[key] = items[index:]
        return checkpoint

    def progress(self):
        return {
            "checkpoint": self.checkpoint(),
            "done_in_this_execution": self.done,
            "stopped_by": self.stopped_by,
        }

    def save(self):
        self._last_save = self._clock()
        self.task_exec.save_progress(self.progress())

    def _save_if_due(self):
        if (
            self.done % settings.RESUMABLE_TASK_PROGRESS_INTERVAL == 0
            or self._clock() - self._last_save > self.SAVE_SECONDS
        ):
            self.save()

    def continue_task(self, stopped_by=None):
        """
        Agenda a continuação a partir do checkpoint e termina esta execução
        com o status "continued".

        Levanta ``NotProgressingError`` se o checkpoint não mudou desde o
        recebido (itens refeitos não contam como avanço) e
        ``MaxContinuationsError`` se o número máximo de continuações foi
        atingido: a task deve então terminar a execução como interrompida.
        """
        if stopped_by:
            self.stopped_by = stopped_by
        checkpoint = self.checkpoint()
        if checkpoint == (self.previous or {}):
            raise NotProgressingError(
                f"Stopped by {self.stopped_by} without progress since the "
                f"checkpoint received: continuation not scheduled"
            )
        number = self.task_exec.continuation_number
        if number >= settings.RESUMABLE_TASK_MAX_CONTINUATIONS:
            raise MaxContinuationsError(
                f"Stopped by {self.stopped_by} after {number} continuations "
                f"(RESUMABLE_TASK_MAX_CONTINUATIONS): continuation not scheduled"
            )
        progress = self.progress()
        progress["continuation_task_id"] = str(uuid.uuid4())
        self.task_exec.add_event(
            {
                "operation": f"Stopped by {self.stopped_by}: continuation scheduled",
                "total_pending": sum(
                    len(value)
                    for value in checkpoint.values()
                    if isinstance(value, list)
                ),
                "continuation_task_id": progress["continuation_task_id"],
            }
        )
        # grava antes de agendar: a continuação lê o checkpoint do TaskTracker
        self.task_exec.finish(continued=True, progress=progress)
        send_waiting_for_broker(
            self.task.apply_async,
            task_id=progress["continuation_task_id"],
            kwargs={
                **self.kwargs,
                "parent_execution_id": self.task_exec.tracker_id,
            },
        )
        self.ended = True
        return progress

    def finish(self, **kwargs):
        """Termina a execução ou, se ela parou, agenda a continuação."""
        if self.stopped:
            return self.continue_or_interrupt()
        self.task_exec.finish(**kwargs)
        self.ended = True

    def interrupt(self, exception):
        self.task_exec.finish(
            exception=exception,
            exc_traceback=exception.__traceback__,
            progress=self.progress(),
        )
        self.ended = True

    @contextmanager
    def running(self):
        """
        Corpo da task: o ``SoftTimeLimitExceeded`` gera a continuação, e
        qualquer outro erro interrompe a execução, com o checkpoint.
        """
        try:
            yield self
        except SoftTimeLimitExceeded:
            self.continue_or_interrupt(stopped_by="soft_time_limit")
        except Exception as e:
            if not self.ended:
                self.interrupt(e)
            if self.reraise:
                raise

    def continue_or_interrupt(self, stopped_by=None):
        """
        ``continue_task``; se a continuação for recusada ou falhar, termina
        a execução como interrompida, com o motivo e o checkpoint.
        """
        try:
            return self.continue_task(stopped_by=stopped_by)
        except Exception as e:
            self.interrupt(e)
            if self.reraise:
                raise


def start_resumable(task, local_vars, item, execution_class=None, reraise=False):
    """
    ``TaskExecution`` (ou ``execution_class``, uma subclasse) e
    ``Resumption`` de uma task retomável, com ``local_vars = locals()`` da
    task: o nome do registro é o da própria task, e os parâmetros da
    assinatura são os registrados e os repassados à continuação.
    """
    kwargs = call_kwargs(task, local_vars)
    task_exec = (execution_class or TaskExecution)(
        name=task.name,
        item=item,
        params=kwargs,
        parent_execution_id=local_vars.get("parent_execution_id"),
        task_id=task.request.id,
    )
    checkpoint = local_vars.get("checkpoint")
    if checkpoint is None and local_vars.get("parent_execution_id"):
        checkpoint = task_exec.parent and task_exec.parent.checkpoint
        if not checkpoint:
            # começar do zero refaria o que já foi concluído
            error = MissingCheckpointError(
                f"Execution {local_vars['parent_execution_id']} has no checkpoint"
            )
            task_exec.finish(exception=error)
            raise error
    resumption = Resumption(task_exec, task, kwargs, checkpoint, reraise=reraise)
    return task_exec, resumption
