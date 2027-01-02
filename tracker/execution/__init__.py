"""
Registro e retomada da execução de tasks, para qualquer app.

- ``dispatch``: envio de tasks que espera o broker voltar e limite da fila;
- ``record``: ``TaskExecution``, o registro de uma execução no ``TaskTracker``;
- ``resumable``: ``Resumption`` e ``start_resumable``, a retomada após
  interrupção (orçamento de tempo, checkpoint e continuação);
- ``recovery``: retomada manual ou periódica das execuções que pararam.
"""

from tracker.execution.dispatch import (
    BrokerUnavailableError,
    queue_is_full,
    send_waiting_for_broker,
)
from tracker.execution.record import NothingToProcess, TaskExecution
from tracker.execution.resumable import (
    CONTINUATION_PARAMS,
    MaxContinuationsError,
    NotProgressingError,
    Resumption,
    start_resumable,
    task_options,
)

__all__ = [
    "BrokerUnavailableError",
    "CONTINUATION_PARAMS",
    "MaxContinuationsError",
    "NotProgressingError",
    "NothingToProcess",
    "Resumption",
    "TaskExecution",
    "queue_is_full",
    "send_waiting_for_broker",
    "start_resumable",
    "task_options",
]
