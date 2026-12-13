"""
Registro e retomada da execução de tasks, para qualquer app.

- ``record``: ``TaskExecution``, o registro de uma execução no ``TaskTracker``;
- ``resumable``: ``Resumption`` e ``start_resumable``, a retomada após
  interrupção (orçamento de tempo, checkpoint e continuação).
"""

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
    "CONTINUATION_PARAMS",
    "MaxContinuationsError",
    "NotProgressingError",
    "NothingToProcess",
    "Resumption",
    "TaskExecution",
    "start_resumable",
    "task_options",
]
