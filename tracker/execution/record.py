"""
Registro da execução de uma task no ``TaskTracker``.

``TaskExecution`` acumula, em ordem, as etapas, os números e os erros de
uma execução e grava tudo em ``TaskTracker.detail``: os parâmetros no
início, o parcial junto com cada progresso e o resultado ao terminar. Usado por
qualquer app; a retomada após interrupção fica em
``tracker.execution.resumable``.
"""

import json
import sys
import time
import traceback
from contextlib import contextmanager

from celery.exceptions import Ignore, SoftTimeLimitExceeded

from tracker.execution.dispatch import BrokerUnavailableError
from tracker.models import TaskTracker, UnexpectedEvent


class NothingToProcess(Exception): ...


class AlreadyResumedError(Ignore):
    """
    A execução anterior já tem continuação (ex.: foi retomada manualmente
    enquanto a continuação estava na fila). O Celery descarta a task.
    """


class TaskExecution:
    """
    Wrapper para TaskTracker que registra, em ordem cronológica, as etapas
    executadas por uma task e persiste tudo em ``TaskTracker.detail``
    (parâmetros no início, parcial a cada ``save_progress`` e resultado ao
    finalizar).

    Guarda no máximo ``MAX_STORED_ERRORS`` erros, mas conta todos.

    Postgres (jsonb) não preserva a ordem das chaves e o widget do admin
    as exibe em ordem alfabética; por isso a ordem é dada por listas e por
    prefixos numéricos nas chaves do nível de topo.

    Estrutura de ``detail``::

        {
          "1_summary": {
            "result": "running" | "completed" | "completed with errors"
                      | "interrupted (ValueError: ...)",
            "duration": "1m05.2s",
            "total_to_process": 10, "total_processed": 9, "total_errors": 1,
            "status": {  # distribuição de status antes e depois (add_status)
              "1_before": {"article": {"migration=TODO | qa_ws=TODO": 10}},
              "2_after": {"article": {"migration=TODO | qa_ws=TODO": 1,
                                      "migration=DONE | qa_ws=TODO": 9}},
              "3_changes": {"article": {"migration=TODO | qa_ws=TODO": "10 -> 1",
                                        "migration=DONE | qa_ws=TODO": "0 -> 9"}},
            },
            ...  # números registrados com add_number
          },
          "2_params": {...},
          "3_steps": [
            {"#1 Start": {"elapsed": "0.0s",
                          "status": {"article": {"migration=TODO": 10}}}},
            {"#2 migrate_document_records": {"elapsed": "3.1s", "response": {...}}},
            {"#3 Created or updated ...": {"elapsed": "3.2s",
                "status_changes": {"article": {"migration=TODO": "10 -> 1",
                                               "migration=DONE": "0 -> 9"}}}},
            {"#4 ERROR ValueError: ...": {"elapsed": "3.4s", "item": "S0034-..."}},
          ],
          "4_errors": [{"step": "#4", "item": ..., "type": ..., "message": ..., "traceback": [...]}],
          "5_data": ...,
        }
    """

    MAX_STORED_ERRORS = 500

    def __init__(self, name, item, params, parent_execution_id=None, task_id=None):
        self.params = params
        # continuação (ver tracker.execution.resumable): liga ao TaskTracker
        # que parou
        self.parent = (
            TaskTracker.objects.filter(id=parent_execution_id).first()
            if parent_execution_id
            else None
        )
        if self.parent and self.parent.continuations.exists():
            raise AlreadyResumedError(
                f"Execution {parent_execution_id} was already resumed"
            )
        self.task_tracker = TaskTracker.create(
            name=name,
            item=item,
            parent=self.parent,
            task_id=task_id,
            detail=self._to_json({"2_params": params}),
        )
        self.steps = []
        self.stats = {}
        self.errors = []
        self.errors_count = 0
        # distribuição de status por entidade: a da primeira chamada de
        # add_status e a mais recente
        self.first_status = {}
        self.last_status = {}
        self._started = time.monotonic()

    @property
    def item(self):
        return self.task_tracker.item

    @item.setter
    def item(self, value):
        self.task_tracker.item = value

    @property
    def tracker_id(self):
        return self.task_tracker.id

    @property
    def continuation_number(self):
        return self.task_tracker.continuation_number or 0

    @contextmanager
    def recording_errors(self, item=None):
        """
        Registra o erro de um item sem interromper o laço. Seguem adiante,
        para a retomada, o ``SoftTimeLimitExceeded`` e o
        ``BrokerUnavailableError`` (sem broker, todos os itens seguintes
        também falhariam).
        """
        try:
            yield
        except (SoftTimeLimitExceeded, BrokerUnavailableError):
            raise
        except Exception:
            self.add_exception(traceback.format_exc(), item=item)

    def save_progress(self, progress):
        """
        Grava o checkpoint no TaskTracker sem terminar a execução, com o
        parcial de ``detail`` (parâmetros, erros e contadores) e os totais,
        para não perdê-los se o worker for terminado à força.
        """
        try:
            self.task_tracker.update_progress(
                self._to_json(progress), detail=self._detail("running")
            )
        except Exception as e:
            exc_type, exc_value, exc_traceback = sys.exc_info()
            UnexpectedEvent.create(
                action="tracker.execution.record.TaskExecution.save_progress",
                item=self.item,
                exception=e,
                exc_traceback=exc_traceback,
            )

    @property
    def total_to_process(self):
        return self.task_tracker.total_to_process

    @total_to_process.setter
    def total_to_process(self, value):
        self.task_tracker.total_to_process = value

    @property
    def total_processed(self):
        return self.task_tracker.total_processed

    @total_processed.setter
    def total_processed(self, value):
        self.task_tracker.total_processed = value

    @staticmethod
    def _format_seconds(seconds):
        minutes, seconds = divmod(seconds, 60)
        if minutes:
            return f"{int(minutes)}m{seconds:04.1f}s"
        return f"{seconds:.1f}s"

    def _add_step(self, title, content=None):
        """
        Acrescenta uma etapa ``{"#N título": {"elapsed": ..., **content}}``,
        em que ``elapsed`` é o tempo decorrido desde o início da task;
        retorna o rótulo "#N".
        """
        number = f"#{len(self.steps) + 1}"
        values = {"elapsed": self._format_seconds(time.monotonic() - self._started)}
        values.update(content or {})
        self.steps.append({f"{number} {title}": values})
        return number

    @staticmethod
    def _parse_exception(exception):
        """
        Normaliza ``exception`` em dict com type / message / traceback.

        Aceita uma Exception, o texto de ``traceback.format_exc()``, uma
        mensagem simples ou um dict (mantido, com o traceback em linhas).
        """
        if isinstance(exception, BaseException):
            return {
                "type": type(exception).__name__,
                "message": str(exception),
            }
        if isinstance(exception, dict):
            error = dict(exception)
            if isinstance(error.get("traceback"), str):
                error.update(TaskExecution._parse_exception(error["traceback"]))
            return error
        text = str(exception).strip()
        if not text.startswith("Traceback"):
            return {"message": text}
        lines = text.splitlines()
        # última linha: "ModuleName.ErrorType: mensagem"
        error_type, _, message = lines[-1].partition(": ")
        return {
            "type": error_type.split(".")[-1],
            "message": message,
            "traceback": lines,
        }

    def add_exception(self, exception, item=None):
        """
        Registra uma falha que não interrompe a task (ex.: um artigo).

        Fica em ``4_errors`` (com traceback) e também como etapa ``ERROR``
        em ``3_steps``, para ser vista na sequência; ``step`` liga os dois.
        Passado de ``MAX_STORED_ERRORS``, só é contado.
        """
        self.errors_count += 1
        if len(self.errors) >= self.MAX_STORED_ERRORS:
            return
        error = self._parse_exception(exception)
        if item is not None:
            error["item"] = str(item)
        headline = ": ".join(
            str(x) for x in (error.get("type"), error.get("message")) if x
        )
        error["step"] = self._add_step(
            f"ERROR {headline}"[:200],
            {"item": error["item"]} if item is not None else None,
        )
        self.errors.append(error)

    def add_event(self, event):
        """
        Registra uma etapa. Se ``event`` é dict com "operation" ou "action",
        esse valor é o título da etapa e as demais chaves, o conteúdo.
        """
        if event is None:
            return
        if isinstance(event, list):
            for item in event:
                self.add_event(item)
            return
        if not isinstance(event, dict):
            self._add_step(str(event))
            return
        content = dict(event)
        title = content.pop("operation", None) or content.pop("action", None)
        if not title and len(content) == 1:
            # ex.: {"websites": [...]}
            title = next(iter(content))
        self._add_step(str(title or "event"), content)

    def add_number(self, name, number):
        self.stats[name] = number

    @staticmethod
    def _format_total_status(items):
        """
        Converte uma lista de totais por combinação de status em
        ``{"migration=DONE | qa_ws=TODO | public_ws=TODO": 23, ...}``.

        Aceita os formatos ``{"total": n, "status": {...}}`` e
        ``{..., "total": n}``.
        """
        formatted = {}
        for item in items or []:
            if not isinstance(item, dict):
                formatted[str(item)] = None
                continue
            if isinstance(item.get("status"), dict):
                status = item["status"]
            else:
                status = {k: v for k, v in item.items() if k != "total"}
            key = " | ".join(
                f"{name[:-len('_status')] if name.endswith('_status') else name}={value}"
                for name, value in status.items()
            )
            formatted[key] = formatted.get(key, 0) + (item.get("total") or 0)
        return formatted

    def add_status(self, label, status_data):
        """
        Registra a etapa ``label`` com a distribuição de status por entidade,
        ``status_data = {entidade: [{"total": n, "status": {...}}, ...]}``.

        Na primeira chamada registra a distribuição completa (``status``);
        nas seguintes, apenas o que mudou (``status_changes``), no formato
        ``{"migration=TODO": "10 -> 1", "migration=DONE": "0 -> 9"}``.
        """
        current = {
            key: self._format_total_status(items)
            for key, items in (status_data or {}).items()
        }
        if not self.first_status:
            self.first_status = current
            self.last_status = current
            self._add_step(label, {"status": current})
            return

        changes = self._status_changes(self.last_status, current)
        self.last_status = current
        self._add_step(label, {"status_changes": changes or "no changes"})

    @staticmethod
    def _status_changes(previous_status, current_status):
        """
        Compara duas distribuições de status e retorna somente as
        combinações cujo total mudou: ``{"article": {"migration=TODO": "10 -> 1"}}``.
        """
        changes = {}
        for key in list(previous_status) + [
            k for k in current_status if k not in previous_status
        ]:
            previous = previous_status.get(key) or {}
            current = current_status.get(key) or {}
            entity_changes = {}
            for combination in list(previous) + [
                c for c in current if c not in previous
            ]:
                before = previous.get(combination, 0)
                after = current.get(combination, 0)
                if before != after:
                    entity_changes[combination] = f"{before} -> {after}"
            if entity_changes:
                changes[key] = entity_changes
        return changes

    @classmethod
    def _to_json(cls, value):
        """
        Converte ``value`` em estrutura serializável em JSON e legível:
        conjuntos viram listas ordenadas, tuplas viram listas, chaves de
        dict que são tuplas viram ``"a | b"`` e demais objetos, ``str``.
        """
        if value is None or isinstance(value, (str, int, float, bool)):
            return value
        if isinstance(value, dict):
            return {
                (
                    " | ".join(str(k) for k in key)
                    if isinstance(key, tuple)
                    else key if isinstance(key, str) else str(key)
                ): cls._to_json(item)
                for key, item in value.items()
            }
        if isinstance(value, (set, frozenset)):
            try:
                value = sorted(value)
            except TypeError:
                value = sorted(value, key=str)
            return [cls._to_json(item) for item in value]
        if isinstance(value, (list, tuple)):
            return [cls._to_json(item) for item in value]
        return str(value)

    def finish(
        self,
        exception=None,
        exc_traceback=None,
        data=None,
        continued=False,
        progress=None,
    ):
        """
        Persiste o resultado no TaskTracker. ``continued``: a execução parou
        de forma controlada e segue em outra (ver
        tracker.execution.resumable). Os erros de itens não a tornam
        interrompida: ao chegar ao fim, fica "finished" (com ``completed``
        False e os erros no resumo).
        """
        try:
            if exception:
                result = f"interrupted ({type(exception).__name__}: {exception})"
            elif exc_traceback:
                result = "interrupted"
            elif continued:
                result = (
                    "continued in another execution (with errors)"
                    if self.errors_count
                    else "continued in another execution"
                )
            elif self.errors_count:
                result = "completed with errors"
            else:
                result = "completed"

            self.task_tracker.finish(
                completed=not (exception or exc_traceback or self.errors_count),
                exception=exception,
                exc_traceback=exc_traceback,
                detail=self._detail(result, data),
                continued=continued,
                progress=self._to_json(progress) if progress is not None else None,
            )
        except Exception as e:
            exc_type, exc_value, exc_traceback = sys.exc_info()
            UnexpectedEvent.create(
                action="tracker.execution.record.TaskExecution.finish",
                item=self.item,
                exception=e,
                exc_traceback=exc_traceback,
            )

    def _detail(self, result, data=None):
        """``detail`` da execução, com ``result`` no resumo."""
        summary = dict(self.stats)
        summary.update(
            {
                "result": result,
                "duration": self._format_seconds(time.monotonic() - self._started),
                "total_to_process": self.total_to_process,
                "total_processed": self.total_processed,
                "total_errors": self.errors_count,
            }
        )
        if self.first_status:
            # distribuição de status antes e depois da execução
            summary["status"] = {
                "1_before": self.first_status,
                "2_after": self.last_status,
                "3_changes": (
                    self._status_changes(self.first_status, self.last_status)
                    or "no changes"
                ),
            }

        detail = {
            "1_summary": summary,
            "2_params": self.params,
            "3_steps": self.steps,
            "4_errors": self.errors,
        }
        if data:
            detail["5_data"] = data
        detail = self._to_json(detail)
        try:
            json.dumps(detail)
        except Exception:
            fixed_detail = {}
            for key, value in detail.items():
                try:
                    json.dumps(value)
                    fixed_detail[key] = value
                except Exception:
                    fixed_detail[key] = str(value)
            detail = fixed_detail
        return detail
