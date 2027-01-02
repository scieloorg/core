"""
Testes de ``tracker.execution.record.TaskExecution``: o registro de uma
execução (etapas, números, erros e resultado) no ``TaskTracker``.
"""

import traceback
import unittest
from unittest.mock import MagicMock, patch

from django.test import TestCase

from tracker.execution import record
from tracker.models import TaskTracker, UnexpectedEvent


class NothingToProcessTest(unittest.TestCase):
    """Testes triviais para a exceção NothingToProcess."""

    def test_is_exception_subclass(self):
        self.assertTrue(issubclass(record.NothingToProcess, Exception))


class TaskExecutionInitTest(TestCase):
    """Testes para TaskExecution.__init__."""

    @patch("tracker.execution.record.TaskTracker")
    def test_init_creates_task_tracker_and_sets_defaults(self, mock_tracker_cls):
        mock_tracker = MagicMock()
        mock_tracker_cls.create.return_value = mock_tracker

        task_exec = record.TaskExecution(name="task", item="item1", params={"a": 1})

        mock_tracker_cls.create.assert_called_once_with(
            name="task",
            item="item1",
            parent=None,
            task_id=None,
            detail={"2_params": {"a": 1}},
        )
        self.assertEqual(task_exec.task_tracker, mock_tracker)
        self.assertEqual(task_exec.params, {"a": 1})
        self.assertEqual(task_exec.steps, [])
        self.assertEqual(task_exec.stats, {})
        self.assertEqual(task_exec.errors, [])
        self.assertEqual(task_exec.first_status, {})
        self.assertEqual(task_exec.last_status, {})


class TaskExecutionPropertiesTest(TestCase):
    """Testes para as propriedades item/total_to_process/total_processed (passthrough)."""

    @patch("tracker.execution.record.TaskTracker")
    def test_item_getter_and_setter_delegate_to_task_tracker(self, mock_tracker_cls):
        mock_tracker = MagicMock()
        mock_tracker_cls.create.return_value = mock_tracker
        task_exec = record.TaskExecution(name="n", item="i", params={})

        mock_tracker.item = "original"
        self.assertEqual(task_exec.item, "original")

        task_exec.item = "changed"
        self.assertEqual(mock_tracker.item, "changed")

    @patch("tracker.execution.record.TaskTracker")
    def test_total_to_process_getter_and_setter_delegate_to_task_tracker(self, mock_tracker_cls):
        mock_tracker = MagicMock()
        mock_tracker_cls.create.return_value = mock_tracker
        task_exec = record.TaskExecution(name="n", item="i", params={})

        mock_tracker.total_to_process = 3
        self.assertEqual(task_exec.total_to_process, 3)

        task_exec.total_to_process = 10
        self.assertEqual(mock_tracker.total_to_process, 10)

    @patch("tracker.execution.record.TaskTracker")
    def test_total_processed_getter_and_setter_delegate_to_task_tracker(self, mock_tracker_cls):
        mock_tracker = MagicMock()
        mock_tracker_cls.create.return_value = mock_tracker
        task_exec = record.TaskExecution(name="n", item="i", params={})

        mock_tracker.total_processed = 1
        self.assertEqual(task_exec.total_processed, 1)

        task_exec.total_processed = 5
        self.assertEqual(mock_tracker.total_processed, 5)


def _new_task_exec(
    mock_tracker_cls,
    total_to_process=0,
    total_processed=0,
    params=None,
    execution_class=record.TaskExecution,
):
    mock_tracker = MagicMock()
    mock_tracker.total_to_process = total_to_process
    mock_tracker.total_processed = total_processed
    mock_tracker_cls.create.return_value = mock_tracker
    task_exec = execution_class(name="n", item="i", params=params or {})
    return task_exec, mock_tracker


def _titles(task_exec):
    """Retorna os títulos das etapas sem o prefixo "#N +Xs "."""
    return [next(iter(step)).split(" ", 1)[1] for step in task_exec.steps]


def _contents(task_exec):
    """Retorna o conteúdo das etapas sem "elapsed"."""
    return [
        {k: v for k, v in next(iter(step.values())).items() if k != "elapsed"}
        for step in task_exec.steps
    ]


class TaskExecutionAddExceptionTest(TestCase):
    """Testes para TaskExecution.add_exception."""

    @patch("tracker.execution.record.TaskTracker")
    def test_add_exception_with_exception_object(self, mock_tracker_cls):
        task_exec, _ = _new_task_exec(mock_tracker_cls)

        try:
            raise ValueError("boom")
        except ValueError as e:
            task_exec.add_exception(e, item="S0001")

        self.assertEqual(
            task_exec.errors,
            [{"type": "ValueError", "message": "boom", "item": "S0001", "step": "#1"}],
        )
        self.assertEqual(_titles(task_exec), ["ERROR ValueError: boom"])
        self.assertEqual(_contents(task_exec), [{"item": "S0001"}])

    @patch("tracker.execution.record.TaskTracker")
    def test_add_exception_parses_format_exc_text(self, mock_tracker_cls):
        task_exec, _ = _new_task_exec(mock_tracker_cls)
        task_exec.add_event({"operation": "first"})

        try:
            raise KeyError("missing")
        except KeyError:
            task_exec.add_exception(traceback.format_exc())

        error = task_exec.errors[0]
        self.assertEqual(error["type"], "KeyError")
        self.assertEqual(error["message"], "'missing'")
        self.assertEqual(error["step"], "#2")
        self.assertIsInstance(error["traceback"], list)
        self.assertTrue(error["traceback"][0].startswith("Traceback"))

    @patch("tracker.execution.record.TaskTracker")
    def test_add_exception_with_plain_message(self, mock_tracker_cls):
        task_exec, _ = _new_task_exec(mock_tracker_cls)

        task_exec.add_exception("Skip publish X")

        self.assertEqual(task_exec.errors, [{"message": "Skip publish X", "step": "#1"}])
        self.assertEqual(_titles(task_exec), ["ERROR Skip publish X"])

    @patch("tracker.execution.record.TaskTracker")
    def test_add_exception_with_dict_keeps_keys(self, mock_tracker_cls):
        task_exec, _ = _new_task_exec(mock_tracker_cls)

        task_exec.add_exception({"issue_id": 3, "traceback": "Traceback ...\nValueError: x"})

        error = task_exec.errors[0]
        self.assertEqual(error["issue_id"], 3)
        self.assertEqual(error["type"], "ValueError")
        self.assertEqual(error["message"], "x")


class TaskExecutionAddEventTest(TestCase):
    """Testes para TaskExecution.add_event."""

    @patch("tracker.execution.record.TaskTracker")
    def test_operation_becomes_step_title(self, mock_tracker_cls):
        task_exec, _ = _new_task_exec(mock_tracker_cls)

        task_exec.add_event({"operation": "migrate_document_records", "response": {"a": 1}})

        self.assertEqual(len(task_exec.steps), 1)
        (title, values), = task_exec.steps[0].items()
        self.assertEqual(title, "#1 migrate_document_records")
        self.assertRegex(values["elapsed"], r"^\d+\.\ds$")
        self.assertEqual(_contents(task_exec), [{"response": {"a": 1}}])

    @patch("tracker.execution.record.TaskTracker")
    def test_action_becomes_step_title(self, mock_tracker_cls):
        task_exec, _ = _new_task_exec(mock_tracker_cls)

        task_exec.add_event({"action": "scheduled", "item": "abc"})

        self.assertEqual(_titles(task_exec), ["scheduled"])
        self.assertEqual(_contents(task_exec), [{"item": "abc"}])

    @patch("tracker.execution.record.TaskTracker")
    def test_single_key_becomes_step_title(self, mock_tracker_cls):
        task_exec, _ = _new_task_exec(mock_tracker_cls)

        task_exec.add_event({"websites": [1]})

        self.assertEqual(_titles(task_exec), ["websites"])

    @patch("tracker.execution.record.TaskTracker")
    def test_operation_without_content_is_ok(self, mock_tracker_cls):
        task_exec, _ = _new_task_exec(mock_tracker_cls)

        task_exec.add_event({"operation": "Scheduled articles publication"})

        self.assertEqual(_contents(task_exec), [{}])

    @patch("tracker.execution.record.TaskTracker")
    def test_list_adds_one_step_per_item_and_none_is_ignored(self, mock_tracker_cls):
        task_exec, _ = _new_task_exec(mock_tracker_cls)

        task_exec.add_event(None)
        task_exec.add_event([{"operation": "a"}, {"operation": "b"}])
        task_exec.add_event({"operation": "c"})

        self.assertEqual(_titles(task_exec), ["a", "b", "c"])
        self.assertEqual(
            [next(iter(step)).split(" ")[0] for step in task_exec.steps],
            ["#1", "#2", "#3"],
        )


class TaskExecutionAddNumberTest(TestCase):
    """Testes para TaskExecution.add_number."""

    @patch("tracker.execution.record.TaskTracker")
    def test_add_number_sets_stats_key(self, mock_tracker_cls):
        task_exec, _ = _new_task_exec(mock_tracker_cls)

        task_exec.add_number("total", 5)

        self.assertEqual(task_exec.stats["total"], 5)


class TaskExecutionFinishTest(TestCase):
    """Testes para TaskExecution.finish: completed flag, resumo, fallback JSON e erro interno."""

    @patch("tracker.execution.record.TaskTracker")
    def test_completed_true_when_no_exception_no_traceback_no_errors(self, mock_tracker_cls):
        task_exec, mock_tracker = _new_task_exec(mock_tracker_cls, 10, 10)

        task_exec.finish()

        kwargs = mock_tracker.finish.call_args.kwargs
        self.assertTrue(kwargs["completed"])
        self.assertIsNone(kwargs["exception"])
        self.assertIsNone(kwargs["exc_traceback"])
        self.assertEqual(kwargs["detail"]["1_summary"]["result"], "completed")

    @patch("tracker.execution.record.TaskTracker")
    def test_completed_false_when_exception_given(self, mock_tracker_cls):
        task_exec, mock_tracker = _new_task_exec(mock_tracker_cls)

        task_exec.finish(exception=ValueError("x"))

        kwargs = mock_tracker.finish.call_args.kwargs
        self.assertFalse(kwargs["completed"])
        self.assertEqual(
            kwargs["detail"]["1_summary"]["result"], "interrupted (ValueError: x)"
        )

    @patch("tracker.execution.record.TaskTracker")
    def test_completed_false_when_exc_traceback_given(self, mock_tracker_cls):
        task_exec, mock_tracker = _new_task_exec(mock_tracker_cls)

        try:
            raise ValueError("boom")
        except ValueError:
            import sys
            _, _, tb = sys.exc_info()
            task_exec.finish(exc_traceback=tb)

        self.assertFalse(mock_tracker.finish.call_args.kwargs["completed"])

    @patch("tracker.execution.record.TaskTracker")
    def test_completed_false_when_errors_present(self, mock_tracker_cls):
        task_exec, mock_tracker = _new_task_exec(mock_tracker_cls)
        task_exec.add_exception(ValueError("previous failure"))

        task_exec.finish()

        kwargs = mock_tracker.finish.call_args.kwargs
        self.assertFalse(kwargs["completed"])
        summary = kwargs["detail"]["1_summary"]
        self.assertEqual(summary["result"], "completed with errors")
        self.assertEqual(summary["total_errors"], 1)
        self.assertEqual(len(kwargs["detail"]["4_errors"]), 1)

    @patch("tracker.execution.record.TaskTracker")
    def test_summary_has_totals_stats_and_duration(self, mock_tracker_cls):
        task_exec, mock_tracker = _new_task_exec(mock_tracker_cls, 7, 3)
        task_exec.add_number("total_articleprocs", 9)

        task_exec.finish(data={"x": 1})

        detail = mock_tracker.finish.call_args.kwargs["detail"]
        summary = detail["1_summary"]
        self.assertEqual(summary["total_to_process"], 7)
        self.assertEqual(summary["total_processed"], 3)
        self.assertEqual(summary["total_articleprocs"], 9)
        self.assertRegex(summary["duration"], r"^\d+\.\ds$")
        self.assertNotIn("status", summary)
        self.assertEqual(detail["5_data"], {"x": 1})

    @patch("tracker.execution.record.TaskTracker")
    def test_falls_back_to_str_for_non_json_serializable_params(self, mock_tracker_cls):
        task_exec, mock_tracker = _new_task_exec(
            mock_tracker_cls, params={"bad": ValueError("cannot serialize me")}
        )

        task_exec.finish()

        detail = mock_tracker.finish.call_args.kwargs["detail"]
        # only the non-serializable value is stringified
        self.assertEqual(detail["2_params"], {"bad": "cannot serialize me"})
        # the remaining, serializable fields are preserved as-is
        self.assertEqual(detail["1_summary"]["total_to_process"], 0)
        self.assertEqual(detail["3_steps"], [])
        self.assertEqual(detail["4_errors"], [])

    @patch("tracker.execution.record.TaskTracker")
    def test_falls_back_to_str_for_non_serializable_set_value(self, mock_tracker_cls):
        task_exec, mock_tracker = _new_task_exec(mock_tracker_cls, params={"bad": {1, 2, 3}})

        task_exec.finish()

        detail = mock_tracker.finish.call_args.kwargs["detail"]
        self.assertEqual(detail["2_params"], {"bad": [1, 2, 3]})

    @patch("tracker.execution.record.TaskTracker")
    def test_tuple_keys_and_sets_become_readable_json(self, mock_tracker_cls):
        task_exec, mock_tracker = _new_task_exec(mock_tracker_cls)
        task_exec.add_event({
            "operation": "selected",
            "response": {(4277, "rsp"): {"issue_proc_id_list": {16203, 16196}}},
        })

        task_exec.finish()

        detail = mock_tracker.finish.call_args.kwargs["detail"]
        step = detail["3_steps"][0]["#1 selected"]
        self.assertEqual(
            step["response"], {"4277 | rsp": {"issue_proc_id_list": [16196, 16203]}}
        )

    @patch("tracker.execution.record.UnexpectedEvent")
    @patch("tracker.execution.record.TaskTracker")
    def test_calls_unexpected_event_create_when_task_tracker_finish_raises(
        self, mock_tracker_cls, mock_unexpected_event
    ):
        task_exec, mock_tracker = _new_task_exec(mock_tracker_cls)
        mock_tracker.item = "item-x"
        mock_tracker.finish.side_effect = Exception("db unavailable")

        task_exec.finish()

        mock_unexpected_event.create.assert_called_once()
        kwargs = mock_unexpected_event.create.call_args.kwargs
        self.assertEqual(kwargs["action"], "tracker.execution.record.TaskExecution.finish")
        self.assertEqual(kwargs["item"], "item-x")


class TaskExecutionStoredErrorsTest(TestCase):
    @patch("tracker.execution.record.TaskTracker")
    def test_stored_errors_are_limited_but_all_are_counted(self, mock_tracker_cls):
        task_exec, mock_tracker = _new_task_exec(mock_tracker_cls)
        with patch.object(record.TaskExecution, "MAX_STORED_ERRORS", 2):
            for number in range(3):
                task_exec.add_exception(ValueError(f"erro {number}"), item=number)
        self.assertEqual(len(task_exec.errors), 2)
        self.assertEqual(task_exec.errors_count, 3)

        task_exec.finish()

        summary = mock_tracker.finish.call_args.kwargs["detail"]["1_summary"]
        self.assertEqual(summary["total_errors"], 3)
        self.assertEqual(summary["result"], "completed with errors")


class TaskExecutionAddStatusTest(TestCase):
    @patch("tracker.execution.record.TaskTracker")
    def test_first_call_records_full_status_then_only_changes(self, mock_tracker_cls):
        task_exec, mock_tracker = _new_task_exec(mock_tracker_cls)
        task_exec.add_status("Start", {"item": [{"status": "TODO", "total": 2}]})
        task_exec.add_status(
            "Done",
            {"item": [{"status": "TODO", "total": 0}, {"status": "DONE", "total": 2}]},
        )
        self.assertEqual(_titles(task_exec), ["Start", "Done"])
        start, done = _contents(task_exec)
        self.assertEqual(start, {"status": {"item": {"status=TODO": 2}}})
        self.assertEqual(
            done,
            {"status_changes": {"item": {"status=TODO": "2 -> 0", "status=DONE": "0 -> 2"}}},
        )


class TaskExecutionFinishFailureTest(TestCase):
    def test_finish_failure_records_action_and_item(self):
        execution = record.TaskExecution("migration", "journal-7", {})

        with patch.object(TaskTracker, "finish", side_effect=ValueError("cannot save")):
            execution.finish()

        event = UnexpectedEvent.objects.get()
        self.assertEqual(event.action, "tracker.execution.record.TaskExecution.finish")
        self.assertEqual(event.item, "journal-7")
        self.assertEqual(event.exception_msg, "cannot save")
