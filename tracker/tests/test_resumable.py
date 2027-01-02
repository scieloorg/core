"""
Testes de ``tracker.execution.resumable``: orçamento de tempo, checkpoint e
continuação encadeada no ``TaskTracker``.
"""

from unittest.mock import MagicMock

from celery.exceptions import SoftTimeLimitExceeded
from django.test import SimpleTestCase, TestCase, override_settings
from kombu.exceptions import OperationalError

from tracker import choices as tracker_choices
from tracker.execution import BrokerUnavailableError, TaskExecution
from tracker.execution.resumable import (
    MaxContinuationsError,
    NotProgressingError,
    Resumption,
    call_kwargs,
)
from tracker.models import TaskTracker


def fake_run(journal_acron_list=None, checkpoint=None, parent_execution_id=None): ...


class FakeSource:
    def __init__(self, state):
        self.state = state

    def get_checkpoint(self):
        return self.state


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def _resumption(checkpoint=None, clock=None, continuation_number=0, kwargs=None):
    task_exec = MagicMock(continuation_number=continuation_number, tracker_id=99)
    task = MagicMock()
    task.apply_async.return_value = MagicMock(id="celery-id")
    resumption = Resumption(
        task_exec,
        task,
        kwargs if kwargs is not None else {"collection_acron": "scl"},
        checkpoint,
        clock=clock or FakeClock(),
    )
    return resumption, task_exec, task


@override_settings(
    RESUMABLE_TASK_TIME_BUDGET=100,
    RESUMABLE_TASK_SOFT_TIME_LIMIT=1000,
    RESUMABLE_TASK_MAX_CONTINUATIONS=3,
    RESUMABLE_TASK_PROGRESS_INTERVAL=2,
)
class ResumptionTest(SimpleTestCase):
    def test_each_goes_through_all_items_and_clears_the_key(self):
        resumption, task_exec, task = _resumption()
        self.assertEqual(list(resumption.each("pending", [1, 2, 3])), [1, 2, 3])
        self.assertFalse(resumption.stopped)
        self.assertEqual(resumption.done, 3)
        self.assertNotIn("pending", resumption.checkpoint())

    def test_each_stops_after_the_time_budget_between_items(self):
        clock = FakeClock()
        resumption, task_exec, task = _resumption(clock=clock)
        seen = []
        for item in resumption.each("pending", [1, 2, 3, 4]):
            seen.append(item)
            if item == 2:
                clock.now = 101  # passou do orçamento durante o item 2
        self.assertEqual(seen, [1, 2])
        self.assertEqual(resumption.stopped_by, "time_budget")
        self.assertEqual(resumption.checkpoint()["pending"], [3, 4])

    def test_budget_is_below_the_soft_time_limit(self):
        with self.settings(
            RESUMABLE_TASK_TIME_BUDGET=5000, RESUMABLE_TASK_SOFT_TIME_LIMIT=1000
        ):
            clock = FakeClock()
            resumption, _, _ = _resumption(clock=clock)
            self.assertEqual(resumption.deadline, 900)

    def test_item_interrupted_by_exception_stays_pending(self):
        resumption, task_exec, task = _resumption()
        with self.assertRaises(SoftTimeLimitExceeded):
            for item in resumption.each("pending", [1, 2, 3]):
                if item == 2:
                    raise SoftTimeLimitExceeded()
        self.assertEqual(resumption.checkpoint()["pending"], [2, 3])
        self.assertEqual(resumption.done, 1)

    def test_resuming_uses_the_pending_items_of_the_checkpoint(self):
        resumption, _, _ = _resumption(
            checkpoint={"pending": [7, 8], "started_at": "x"}
        )
        self.assertTrue(resumption.resuming)
        self.assertEqual(list(resumption.each("pending")), [7, 8])
        self.assertEqual(resumption.checkpoint(), {"started_at": "x"})

    def test_progress_is_saved_every_interval(self):
        resumption, task_exec, task = _resumption()
        list(resumption.each("pending", [1, 2, 3, 4, 5]))
        # RESUMABLE_TASK_PROGRESS_INTERVAL=2: após o 2º e o 4º item
        self.assertEqual(task_exec.save_progress.call_count, 2)
        first = task_exec.save_progress.call_args_list[0].args[0]
        self.assertEqual(first["checkpoint"]["pending"], [3, 4, 5])
        self.assertEqual(first["done_in_this_execution"], 2)

    def test_continue_task_schedules_the_same_task_with_the_checkpoint(self):
        clock = FakeClock()
        resumption, task_exec, task = _resumption(
            clock=clock, kwargs={"collection_acron": "scl", "force_update": True}
        )
        for item in resumption.each("pending", [1, 2, 3]):
            clock.now = 101
        resumption.continue_task()

        finish_kwargs = task_exec.finish.call_args.kwargs
        self.assertTrue(finish_kwargs["continued"])
        self.assertEqual(finish_kwargs["progress"]["checkpoint"], {"pending": [2, 3]})
        # o checkpoint é lido do TaskTracker, não vai na mensagem
        task.apply_async.assert_called_once_with(
            task_id=finish_kwargs["progress"]["continuation_task_id"],
            kwargs={
                "collection_acron": "scl",
                "force_update": True,
                "parent_execution_id": 99,
            },
        )
        self.assertEqual(finish_kwargs["progress"]["stopped_by"], "time_budget")

    def test_continuation_is_refused_without_progress(self):
        clock = FakeClock()
        clock.now = 0
        checkpoint = {"pending": [1, 2]}
        resumption, task_exec, task = _resumption(checkpoint=checkpoint, clock=clock)
        clock.now = 101  # sem tempo nem para o primeiro item
        self.assertEqual(list(resumption.each("pending")), [])
        with self.assertRaises(NotProgressingError):
            resumption.continue_task()
        task.apply_async.assert_not_called()

    def test_continuation_is_refused_when_only_redoing_the_same_items(self):
        # itens refeitos (done > 0) sem mudar o checkpoint não são avanço
        checkpoint = {"harvest": {"scl|": {"page": 1}}}
        resumption, task_exec, task = _resumption(checkpoint=checkpoint)
        resumption.keep("harvest", FakeSource({"scl|": {"page": 1}}).get_checkpoint)
        resumption.step()
        resumption.step()
        with self.assertRaises(NotProgressingError):
            resumption.continue_task(stopped_by="soft_time_limit")
        task.apply_async.assert_not_called()

    def test_first_execution_stopped_after_the_preparation_continues(self):
        # a preparação (seleção) já é avanço: a continuação a pula
        clock = FakeClock()
        resumption, task_exec, task = _resumption(clock=clock)
        clock.now = 101
        self.assertEqual(list(resumption.each("pending", [1, 2])), [])
        resumption.continue_task()
        task.apply_async.assert_called_once()
        self.assertEqual(
            task_exec.finish.call_args.kwargs["progress"]["checkpoint"],
            {"pending": [1, 2]},
        )

    def test_continuation_is_refused_after_the_maximum(self):
        clock = FakeClock()
        resumption, task_exec, task = _resumption(clock=clock, continuation_number=3)
        for item in resumption.each("pending", [1, 2]):
            clock.now = 101
        with self.assertRaises(MaxContinuationsError):
            resumption.continue_task()
        task.apply_async.assert_not_called()

    @override_settings(BROKER_MAX_WAIT=0)
    def test_broker_down_when_scheduling_interrupts_with_the_checkpoint(self):
        clock = FakeClock()
        resumption, task_exec, task = _resumption(clock=clock)
        task.apply_async.side_effect = OperationalError("down")
        for item in resumption.each("pending", [1, 2]):
            clock.now = 101
        resumption.continue_or_interrupt()
        finish_kwargs = task_exec.finish.call_args.kwargs
        self.assertIsInstance(finish_kwargs["exception"], BrokerUnavailableError)
        self.assertEqual(finish_kwargs["progress"]["checkpoint"]["pending"], [2])

    def test_continue_or_interrupt_interrupts_when_refused(self):
        clock = FakeClock()
        resumption, task_exec, task = _resumption(clock=clock, continuation_number=3)
        for item in resumption.each("pending", [1, 2]):
            clock.now = 101
        resumption.continue_or_interrupt()
        finish_kwargs = task_exec.finish.call_args.kwargs
        self.assertIsInstance(finish_kwargs["exception"], MaxContinuationsError)
        self.assertEqual(finish_kwargs["progress"]["checkpoint"]["pending"], [2])

    def test_call_kwargs_copies_the_signature_params_without_continuation(self):
        journal_acron_list = ["abc"]
        local_vars = {
            "self": object(),
            "journal_acron_list": journal_acron_list,
            "checkpoint": {"pending": []},
            "parent_execution_id": 1,
            "task_exec": object(),  # variável local, fora da assinatura
        }
        kwargs = call_kwargs(MagicMock(run=fake_run), local_vars)
        journal_acron_list.append("xyz")
        self.assertEqual(kwargs, {"journal_acron_list": ["abc"]})


@override_settings(
    RESUMABLE_TASK_TIME_BUDGET=100,
    RESUMABLE_TASK_SOFT_TIME_LIMIT=1000,
    RESUMABLE_TASK_MAX_CONTINUATIONS=3,
    RESUMABLE_TASK_PROGRESS_INTERVAL=2,
)
class ResumptionOtherLoopsTest(SimpleTestCase):
    """Laços que não são uma lista de itens (ex.: as páginas de uma coleta)."""

    def test_should_stop_marks_the_stop_by_time_budget(self):
        clock = FakeClock()
        resumption, task_exec, task = _resumption(clock=clock)
        self.assertFalse(resumption.should_stop())
        clock.now = 101
        self.assertTrue(resumption.should_stop())
        self.assertEqual(resumption.stopped_by, "time_budget")

    def test_stop_when_stops_only_after_a_step(self):
        resumption, task_exec, task = _resumption()
        resumption.stop_when("queue_full", lambda: True)
        # cada execução avança ao menos um passo
        self.assertFalse(resumption.should_stop())
        resumption.step()
        self.assertTrue(resumption.should_stop())
        self.assertEqual(resumption.stopped_by, "queue_full")

    def test_stop_when_consults_the_condition_every_n_steps(self):
        resumption, task_exec, task = _resumption()
        condition = MagicMock(return_value=True)
        resumption.stop_when("queue_full", condition, every=2)
        resumption.step()
        self.assertFalse(resumption.should_stop())
        condition.assert_not_called()
        resumption.step()
        self.assertTrue(resumption.should_stop())

    def test_stop_when_goes_on_while_the_condition_is_false(self):
        resumption, task_exec, task = _resumption()
        resumption.stop_when("queue_full", lambda: False)
        resumption.step()
        self.assertFalse(resumption.should_stop())

    def test_keep_puts_the_state_of_the_loop_in_the_checkpoint(self):
        clock = FakeClock()
        source = FakeSource({"scl": {"page": 3}})
        resumption, task_exec, task = _resumption(clock=clock)
        resumption.keep("harvest", source.get_checkpoint)
        resumption.step()
        source.state = {"scl": {"page": 4}}
        clock.now = 101
        self.assertTrue(resumption.should_stop())
        resumption.finish()
        self.assertEqual(
            task_exec.finish.call_args.kwargs["progress"]["checkpoint"],
            {"harvest": {"scl": {"page": 4}}},
        )
        self.assertTrue(task_exec.finish.call_args.kwargs["continued"])

    def test_running_reraises_after_interrupting_when_asked(self):
        resumption, task_exec, task = _resumption()
        resumption.reraise = True
        with self.assertRaises(ValueError):
            with resumption.running():
                raise ValueError("no")
        task_exec.finish.assert_called_once()
        self.assertIsInstance(
            task_exec.finish.call_args.kwargs["exception"], ValueError
        )

    def test_running_does_not_reraise_by_default(self):
        resumption, task_exec, task = _resumption()
        with resumption.running():
            raise ValueError("no")
        self.assertIsInstance(
            task_exec.finish.call_args.kwargs["exception"], ValueError
        )

    def test_refused_continuation_is_reraised_once_when_asked(self):
        clock = FakeClock()
        resumption, task_exec, task = _resumption(clock=clock, continuation_number=3)
        resumption.reraise = True
        resumption.keep("harvest", FakeSource({"scl|": {"page": 2}}).get_checkpoint)
        with self.assertRaises(MaxContinuationsError):
            with resumption.running():
                resumption.step()
                clock.now = 101
                resumption.should_stop()
                resumption.finish()
        task_exec.finish.assert_called_once()


class TaskTrackerContinuationTest(TestCase):
    def test_continuation_is_linked_to_the_execution_that_stopped(self):
        first = TaskExecution(name="app.tasks.x", item="scl", params={})
        second = TaskExecution(
            name="app.tasks.x",
            item="scl",
            params={},
            parent_execution_id=first.tracker_id,
            task_id="celery-2",
        )
        tracker = TaskTracker.objects.get(id=second.tracker_id)
        self.assertEqual(tracker.parent_id, first.tracker_id)
        self.assertEqual(tracker.continuation_number, 1)
        self.assertEqual(tracker.task_id, "celery-2")
        self.assertEqual(second.continuation_number, 1)

    def test_finish_continued_keeps_status_continued_even_with_item_errors(self):
        task_exec = TaskExecution(name="app.tasks.x", item="scl", params={})
        task_exec.add_exception("item failed", item="QA 1")
        task_exec.finish(continued=True, progress={"checkpoint": {"pending": [2]}})
        tracker = TaskTracker.objects.get(id=task_exec.tracker_id)
        self.assertEqual(tracker.status, tracker_choices.TASK_TRACK_STATUS_CONTINUED)
        self.assertEqual(tracker.progress, {"checkpoint": {"pending": [2]}})
        self.assertEqual(
            tracker.detail["1_summary"]["result"],
            "continued in another execution (with errors)",
        )

    def test_finish_reaching_the_end_with_item_errors_is_finished(self):
        task_exec = TaskExecution(name="app.tasks.x", item="scl", params={})
        task_exec.add_exception("page failed", item="page 2")
        task_exec.finish()
        tracker = TaskTracker.objects.get(id=task_exec.tracker_id)
        self.assertEqual(tracker.status, tracker_choices.TASK_TRACK_STATUS_FINISHED)
        self.assertFalse(tracker.completed)
        self.assertEqual(tracker.detail["1_summary"]["result"], "completed with errors")
        self.assertEqual(tracker.detail["1_summary"]["total_errors"], 1)

    def test_finish_with_exception_is_interrupted_even_if_continued(self):
        task_exec = TaskExecution(name="app.tasks.x", item="scl", params={})
        task_exec.finish(exception=ValueError("no"), continued=True)
        tracker = TaskTracker.objects.get(id=task_exec.tracker_id)
        self.assertEqual(tracker.status, tracker_choices.TASK_TRACK_STATUS_INTERRUPTED)

    def test_save_progress_keeps_the_execution_started(self):
        task_exec = TaskExecution(name="app.tasks.x", item="scl", params={})
        task_exec.save_progress({"checkpoint": {"pending": {3, 1}}})
        tracker = TaskTracker.objects.get(id=task_exec.tracker_id)
        self.assertEqual(tracker.status, tracker_choices.TASK_TRACK_STATUS_STARTED)
        self.assertEqual(tracker.progress, {"checkpoint": {"pending": [1, 3]}})

    def test_params_are_saved_at_the_start(self):
        task_exec = TaskExecution(name="app.tasks.x", item="scl", params={"limit": 1})
        tracker = TaskTracker.objects.get(id=task_exec.tracker_id)
        self.assertEqual(tracker.detail, {"2_params": {"limit": 1}})

    def test_save_progress_saves_errors_and_counters(self):
        task_exec = TaskExecution(name="app.tasks.x", item="scl", params={"limit": 1})
        task_exec.total_to_process = 5
        task_exec.total_processed = 2
        task_exec.add_exception("item failed", item="S1")
        task_exec.save_progress({"checkpoint": {"pending": [3]}})
        tracker = TaskTracker.objects.get(id=task_exec.tracker_id)
        self.assertEqual(tracker.total_to_process, 5)
        self.assertEqual(tracker.total_processed, 2)
        self.assertEqual(tracker.detail["1_summary"]["result"], "running")
        self.assertEqual(tracker.detail["1_summary"]["total_errors"], 1)
        self.assertEqual(tracker.detail["2_params"], {"limit": 1})
        self.assertEqual(tracker.detail["4_errors"][0]["item"], "S1")
