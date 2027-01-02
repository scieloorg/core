import logging
import unittest
from unittest.mock import MagicMock, call, patch

from celery.exceptions import Ignore, SoftTimeLimitExceeded
from django.conf import settings
from django.test import override_settings
from kombu.exceptions import OperationalError

from article.models import Article
from pid_provider.tasks import task_provide_pid_for_xml_zip
from tracker.execution import (
    BrokerUnavailableError,
    MaxContinuationsError,
    NotProgressingError,
)
from tracker.execution.resumable import MissingCheckpointError

# Ajuste este caminho se as tasks estiverem em outro módulo.
MODULE_PATH = "article.tasks"
from article.tasks import (  # noqa: E402
    task_dispatch_articles,
    task_export_article_to_articlemeta,
    task_harvest_articles,
    task_process_article_pipeline,
)


def setUpModule():
    """
    Desliga o logging (abaixo de CRITICAL) para todo o módulo de testes,
    evitando ruído de handlers reais (ex.: OpenSearch) configurados no
    settings.LOGGING do Django durante os testes.
    """
    logging.disable(logging.CRITICAL)


def tearDownModule():
    logging.disable(logging.NOTSET)


def make_user(user_id=1, username="roberta"):
    return MagicMock(id=user_id, username=username)


def make_collection(acron3="scl", collection_id=10):
    return MagicMock(acron3=acron3, id=collection_id)


class FakeBuilder:
    """
    Simula ``ArticleIteratorBuilder``: devolve ``items`` e, como os
    harvesters antes de cada página, consulta ``should_stop`` no fim.
    """

    def __init__(self, items=(), checkpoint=None):
        self.items = items
        self.checkpoint = checkpoint or {}
        self.kwargs = None

    def build(self, **kwargs):
        self.kwargs = kwargs
        return self

    def from_harvest(self):
        yield from self.items
        self.kwargs["should_stop"]()

    def get_checkpoint(self):
        return self.checkpoint


def one_item_then_soft_time_limit():
    yield {"xml_url": "http://a", "collection_acron": "scl", "pid": "S1"}
    raise SoftTimeLimitExceeded()


class HarvestTestMixin:
    def setUp(self):
        # TaskTracker grava no banco; estes testes não usam banco
        patcher = patch("tracker.execution.record.TaskTracker")
        self.MockTracker = patcher.start()
        self.addCleanup(patcher.stop)
        self.tracker = self.MockTracker.create.return_value
        self.tracker.configure_mock(
            id="exec-1",
            item="",
            continuation_number=0,
            total_to_process=0,
            total_processed=0,
        )
        # execução anterior, das continuações
        self.parent = self.MockTracker.objects.filter.return_value.first.return_value
        self.parent.continuations.exists.return_value = False

    def finish_kwargs(self):
        return self.tracker.finish.call_args.kwargs

    def summary(self):
        return self.finish_kwargs()["detail"]["1_summary"]


# =======================================================================
# task_harvest_articles
# =======================================================================
class TestTaskHarvestArticles(HarvestTestMixin, unittest.TestCase):

    def test_dispatches_pipeline_task_for_each_yielded_item(self):
        user = make_user()
        with patch(f"{MODULE_PATH}._get_user") as mock_get_user, patch(
            f"{MODULE_PATH}.ArticleIteratorBuilder"
        ) as MockBuilder, patch(
            f"{MODULE_PATH}.task_process_article_pipeline"
        ) as mock_pipeline:
            mock_get_user.return_value = user
            MockBuilder.return_value.from_harvest.return_value = iter(
                [
                    {"xml_url": "http://a", "collection_acron": "scl", "pid": "S1"},
                    {"xml_url": "http://b", "collection_acron": "scl", "pid": "S2"},
                ]
            )

            task_harvest_articles(collection_acron_list=["scl"])

        self.assertEqual(mock_pipeline.apply_async.call_count, 2)
        first_call_kwargs = mock_pipeline.apply_async.call_args_list[0].kwargs["kwargs"]
        self.assertEqual(first_call_kwargs["xml_url"], "http://a")
        self.assertEqual(first_call_kwargs["user_id"], user.id)
        self.assertEqual(first_call_kwargs["username"], user.username)

    def test_none_items_are_skipped(self):
        with patch(f"{MODULE_PATH}._get_user") as mock_get_user, patch(
            f"{MODULE_PATH}.ArticleIteratorBuilder"
        ) as MockBuilder, patch(
            f"{MODULE_PATH}.task_process_article_pipeline"
        ) as mock_pipeline:
            mock_get_user.return_value = make_user()
            MockBuilder.return_value.from_harvest.return_value = iter(
                [None, {"xml_url": "http://a"}, None]
            )

            task_harvest_articles()

        self.assertEqual(mock_pipeline.apply_async.call_count, 1)

    def test_builder_is_constructed_with_expected_kwargs_including_stop(self):
        with patch(f"{MODULE_PATH}._get_user") as mock_get_user, patch(
            f"{MODULE_PATH}.ArticleIteratorBuilder"
        ) as MockBuilder, patch(f"{MODULE_PATH}.task_process_article_pipeline"):
            user = make_user()
            mock_get_user.return_value = user
            MockBuilder.return_value.from_harvest.return_value = iter([])

            task_harvest_articles(
                collection_acron_list=["scl"],
                journal_acron_list=["abc"],
                from_date="2024-01-01",
                until_date="2024-12-31",
                force_update=True,
                limit=10,
                timeout=30,
                opac_url="www.custom.br",
                stop=5,
            )

        _, kwargs = MockBuilder.call_args
        self.assertIs(kwargs["user"], user)
        self.assertEqual(kwargs["collection_acron_list"], ["scl"])
        self.assertEqual(kwargs["journal_acron_list"], ["abc"])
        self.assertEqual(kwargs["from_date"], "2024-01-01")
        self.assertEqual(kwargs["until_date"], "2024-12-31")
        self.assertTrue(kwargs["force_update"])
        self.assertEqual(kwargs["limit"], 10)
        self.assertEqual(kwargs["timeout"], 30)
        self.assertEqual(kwargs["opac_url"], "www.custom.br")
        self.assertEqual(kwargs["stop"], 5)
        self.assertIsNone(kwargs["checkpoint"])

    def test_get_user_failure_creates_event_and_reraises_original_exception(self):
        with patch(f"{MODULE_PATH}._get_user") as mock_get_user, patch(
            f"{MODULE_PATH}.UnexpectedEvent"
        ) as MockEvent:
            mock_get_user.side_effect = RuntimeError("boom")

            with self.assertRaisesRegex(RuntimeError, "boom"):
                task_harvest_articles(
                    collection_acron_list=["scl", "mex"],
                    journal_acron_list=["abc"],
                )

        MockEvent.create.assert_called_once()
        self.assertIsInstance(self.finish_kwargs()["exception"], RuntimeError)

    def test_exception_during_harvest_interrupts_creates_event_and_reraises(self):
        with patch(f"{MODULE_PATH}._get_user") as mock_get_user, patch(
            f"{MODULE_PATH}.ArticleIteratorBuilder"
        ) as MockBuilder, patch(f"{MODULE_PATH}.UnexpectedEvent") as MockEvent:
            mock_get_user.return_value = make_user()
            MockBuilder.return_value.from_harvest.side_effect = RuntimeError("boom")

            with self.assertRaises(RuntimeError):
                task_harvest_articles(
                    collection_acron_list=["scl", "mex"],
                    journal_acron_list=["abc"],
                )

        MockEvent.create.assert_called_once()
        _, kwargs = MockEvent.create.call_args
        self.assertEqual(kwargs["action"], "task_harvest_articles")
        self.assertEqual(kwargs["item"], "scl-mex-abc")
        self.assertIsInstance(kwargs["exception"], RuntimeError)
        self.assertEqual(kwargs["detail"]["collection_acron_list"], ["scl", "mex"])
        # a execução termina interrompida, uma única vez
        self.tracker.finish.assert_called_once()
        self.assertIsInstance(self.finish_kwargs()["exception"], RuntimeError)

    def test_records_start_progress_and_finish(self):
        with patch(f"{MODULE_PATH}._get_user") as mock_get_user, patch(
            f"{MODULE_PATH}.ArticleIteratorBuilder"
        ) as MockBuilder, patch(f"{MODULE_PATH}.task_process_article_pipeline"):
            mock_get_user.return_value = make_user()
            MockBuilder.return_value.from_harvest.return_value = iter(
                [
                    {"xml_url": "http://a", "collection_acron": "scl", "pid": "S1"},
                    {"xml_url": "http://b", "collection_acron": "scl", "pid": "S2"},
                ]
            )

            task_harvest_articles(collection_acron_list=["scl"], from_date="2024-01-01")

        create_kwargs = self.MockTracker.create.call_args.kwargs
        self.assertEqual(create_kwargs["name"], "article.tasks.task_harvest_articles")
        self.assertEqual(create_kwargs["item"], "scl")
        self.assertIsNone(create_kwargs["parent"])
        # os problemas da coleta vão para o registro da execução
        on_error = MockBuilder.call_args.kwargs["on_error"]
        self.assertEqual(on_error.__func__.__name__, "add_exception")
        params = self.finish_kwargs()["detail"]["2_params"]
        self.assertEqual(params["from_date"], "2024-01-01")
        self.assertEqual(params["collection_acron_list"], ["scl"])
        self.assertEqual(self.summary()["result"], "completed")
        self.assertEqual(self.tracker.total_processed, 2)
        self.assertFalse(self.finish_kwargs()["continued"])

    def test_dispatch_failure_is_registered_and_harvest_continues(self):
        with patch(f"{MODULE_PATH}._get_user") as mock_get_user, patch(
            f"{MODULE_PATH}.ArticleIteratorBuilder"
        ) as MockBuilder, patch(
            f"{MODULE_PATH}.task_process_article_pipeline"
        ) as mock_pipeline:
            mock_get_user.return_value = make_user()
            MockBuilder.return_value.from_harvest.return_value = iter(
                [
                    {"xml_url": "http://a", "collection_acron": "scl", "pid": "S1"},
                    {"xml_url": "http://b", "collection_acron": "scl", "pid": "S2"},
                ]
            )
            mock_pipeline.apply_async.side_effect = [RuntimeError("broker"), None]

            task_harvest_articles(collection_acron_list=["scl"])

        self.assertEqual(mock_pipeline.apply_async.call_count, 2)
        error = self.finish_kwargs()["detail"]["4_errors"][0]
        self.assertEqual(error["item"], "scl S1")
        self.assertEqual(error["type"], "RuntimeError")
        self.assertEqual(self.tracker.total_processed, 1)
        self.assertEqual(self.summary()["result"], "completed with errors")

    @override_settings(BROKER_MAX_WAIT=60, BROKER_RETRY_INTERVAL=5)
    def test_waits_for_the_broker_and_sends_the_same_document(self):
        with patch(f"{MODULE_PATH}._get_user") as mock_get_user, patch(
            f"{MODULE_PATH}.ArticleIteratorBuilder"
        ) as MockBuilder, patch(
            "tracker.execution.dispatch.time.sleep"
        ) as mock_sleep, patch(
            f"{MODULE_PATH}.task_process_article_pipeline"
        ) as mock_pipeline:
            mock_get_user.return_value = make_user()
            MockBuilder.return_value.from_harvest.return_value = iter(
                [
                    {"xml_url": "http://a", "collection_acron": "scl", "pid": "S1"},
                ]
            )
            mock_pipeline.apply_async.side_effect = [OperationalError("down"), None]

            task_harvest_articles(collection_acron_list=["scl"])

        self.assertEqual(
            [
                c.kwargs["kwargs"]["pid"]
                for c in mock_pipeline.apply_async.call_args_list
            ],
            ["S1", "S1"],
        )
        mock_sleep.assert_called_once_with(5)
        self.assertEqual(self.tracker.total_processed, 1)
        self.assertEqual(self.summary()["result"], "completed")

    @override_settings(BROKER_MAX_WAIT=0)
    def test_broker_down_for_too_long_interrupts_with_the_checkpoint(self):
        checkpoint = {"scl|": {"page": 67}}
        builder = FakeBuilder(
            items=[
                {"xml_url": "http://a", "collection_acron": "scl", "pid": "S1"},
                {"xml_url": "http://b", "collection_acron": "scl", "pid": "S2"},
            ],
            checkpoint=checkpoint,
        )
        with patch(f"{MODULE_PATH}._get_user") as mock_get_user, patch(
            f"{MODULE_PATH}.ArticleIteratorBuilder", side_effect=builder.build
        ), patch(f"{MODULE_PATH}.UnexpectedEvent") as MockEvent, patch(
            f"{MODULE_PATH}.task_process_article_pipeline"
        ) as mock_pipeline:
            mock_get_user.return_value = make_user()
            mock_pipeline.apply_async.side_effect = OperationalError("down")
            with self.assertRaises(BrokerUnavailableError):
                task_harvest_articles(collection_acron_list=["scl"])

        # não passa para o documento seguinte
        self.assertEqual(mock_pipeline.apply_async.call_count, 1)
        self.assertEqual(
            self.finish_kwargs()["progress"]["checkpoint"], {"harvest": checkpoint}
        )
        MockEvent.create.assert_called_once()

    def test_full_queue_stops_and_schedules_continuation(self):
        builder = FakeBuilder(
            items=[{"xml_url": "http://a", "collection_acron": "scl", "pid": "S1"}],
            checkpoint={"scl|": {"page": 2}},
        )
        with patch(f"{MODULE_PATH}._get_user") as mock_get_user, patch(
            f"{MODULE_PATH}.ArticleIteratorBuilder", side_effect=builder.build
        ), patch(f"{MODULE_PATH}.task_process_article_pipeline"), patch(
            f"{MODULE_PATH}.queue_is_full", return_value=True
        ), patch.object(
            task_harvest_articles, "apply_async"
        ) as mock_apply:
            mock_get_user.return_value = make_user()
            task_harvest_articles(collection_acron_list=["scl"])

        self.assertEqual(
            mock_apply.call_args.kwargs["kwargs"]["parent_execution_id"], "exec-1"
        )
        self.assertEqual(
            self.finish_kwargs()["progress"]["checkpoint"],
            {"harvest": {"scl|": {"page": 2}}},
        )
        self.assertEqual(self.finish_kwargs()["progress"]["stopped_by"], "queue_full")

    def test_only_the_result_that_is_read_is_stored(self):
        self.assertTrue(task_process_article_pipeline.ignore_result)
        self.assertTrue(task_harvest_articles.ignore_result)
        self.assertFalse(task_provide_pid_for_xml_zip.ignore_result)

    def _run(self, builder, **kwargs):
        with patch(f"{MODULE_PATH}._get_user") as mock_get_user, patch(
            f"{MODULE_PATH}.ArticleIteratorBuilder"
        ) as MockBuilder, patch(f"{MODULE_PATH}.task_process_article_pipeline"), patch(
            f"{MODULE_PATH}.UnexpectedEvent"
        ) as MockEvent, patch(
            "tracker.execution.resumable.time_budget", return_value=-1
        ), patch.object(
            task_harvest_articles, "apply_async"
        ) as mock_apply:
            mock_get_user.return_value = make_user()
            MockBuilder.side_effect = builder.build
            error = None
            try:
                task_harvest_articles(collection_acron_list=["scl"], **kwargs)
            except Exception as e:
                error = e
        return mock_apply, MockEvent, error

    def test_time_budget_stop_schedules_continuation(self):
        builder = FakeBuilder(
            items=[{"xml_url": "http://a", "collection_acron": "scl", "pid": "S1"}],
            checkpoint={"scl|": {"from_date": "2024-01-31T10:30:15.654000"}},
        )
        mock_apply, MockEvent, error = self._run(builder, from_date="2024-01-01")

        self.assertIsNone(error)
        kwargs = mock_apply.call_args.kwargs["kwargs"]
        # o checkpoint fica no TaskTracker; não vai na mensagem
        self.assertNotIn("checkpoint", kwargs)
        self.assertEqual(
            self.finish_kwargs()["progress"]["checkpoint"],
            {"harvest": {"scl|": {"from_date": "2024-01-31T10:30:15.654000"}}},
        )
        self.assertEqual(kwargs["parent_execution_id"], "exec-1")
        # mesmos parâmetros da coleta original
        self.assertEqual(kwargs["from_date"], "2024-01-01")
        self.assertEqual(kwargs["collection_acron_list"], ["scl"])
        self.assertTrue(self.finish_kwargs()["continued"])
        self.assertEqual(self.finish_kwargs()["progress"]["stopped_by"], "time_budget")
        self.assertEqual(self.finish_kwargs()["progress"]["done_in_this_execution"], 1)
        MockEvent.create.assert_not_called()

    def test_soft_time_limit_schedules_continuation(self):
        builder = FakeBuilder(
            items=one_item_then_soft_time_limit(),
            checkpoint={"scl|": {"from_date": "2024-01-01"}},
        )
        mock_apply, MockEvent, error = self._run(builder)

        self.assertIsNone(error)
        mock_apply.assert_called_once()
        self.assertTrue(self.finish_kwargs()["continued"])
        self.assertEqual(
            self.finish_kwargs()["progress"]["stopped_by"], "soft_time_limit"
        )
        MockEvent.create.assert_not_called()

    def test_stop_without_progress_is_interrupted(self):
        # a continuação parou sem despachar nada e sem avançar o checkpoint
        checkpoint = {"scl|": {"from_date": "2024-01-01"}}
        builder = FakeBuilder(items=[], checkpoint=checkpoint)
        mock_apply, MockEvent, error = self._run(
            builder, checkpoint={"harvest": checkpoint}, parent_execution_id="exec-0"
        )

        self.assertIsInstance(error, NotProgressingError)
        mock_apply.assert_not_called()
        self.assertIsInstance(self.finish_kwargs()["exception"], NotProgressingError)
        MockEvent.create.assert_called_once()

    def test_max_continuations_is_interrupted(self):
        self.tracker.continuation_number = settings.RESUMABLE_TASK_MAX_CONTINUATIONS
        builder = FakeBuilder(
            items=[{"xml_url": "http://a", "collection_acron": "scl", "pid": "S1"}],
            checkpoint={"scl|": {"from_date": "2024-01-02"}},
        )
        mock_apply, MockEvent, error = self._run(builder)

        self.assertIsInstance(error, MaxContinuationsError)
        mock_apply.assert_not_called()
        self.tracker.finish.assert_called_once()
        MockEvent.create.assert_called_once()

    def test_soft_time_limit_before_harvest_is_interrupted(self):
        with patch(f"{MODULE_PATH}._get_user") as mock_get_user, patch(
            f"{MODULE_PATH}.UnexpectedEvent"
        ) as MockEvent, patch.object(
            task_harvest_articles, "apply_async"
        ) as mock_apply:
            mock_get_user.side_effect = SoftTimeLimitExceeded()
            # nada feito: a continuação é recusada
            with self.assertRaises(NotProgressingError):
                task_harvest_articles(collection_acron_list=["scl"])

        mock_apply.assert_not_called()
        self.tracker.finish.assert_called_once()
        MockEvent.create.assert_called_once()

    def test_continuation_is_linked_to_parent_execution(self):
        parent = self.MockTracker.objects.filter.return_value.first.return_value
        with patch(f"{MODULE_PATH}._get_user") as mock_get_user, patch(
            f"{MODULE_PATH}.ArticleIteratorBuilder"
        ) as MockBuilder, patch(f"{MODULE_PATH}.task_process_article_pipeline"):
            mock_get_user.return_value = make_user()
            MockBuilder.return_value.from_harvest.return_value = iter([])

            task_harvest_articles(
                collection_acron_list=["scl"],
                checkpoint={"harvest": {"scl|": {"from_date": "2024-01-01"}}},
                parent_execution_id="exec-0",
            )

        self.MockTracker.objects.filter.assert_called_once_with(id="exec-0")
        self.assertIs(self.MockTracker.create.call_args.kwargs["parent"], parent)
        self.assertEqual(
            MockBuilder.call_args.kwargs["checkpoint"],
            {"scl|": {"from_date": "2024-01-01"}},
        )

    def test_continuation_reads_the_checkpoint_of_the_parent(self):
        self.parent.checkpoint = {"harvest": {"scl|": {"page": 68}}}
        with patch(f"{MODULE_PATH}._get_user") as mock_get_user, patch(
            f"{MODULE_PATH}.ArticleIteratorBuilder"
        ) as MockBuilder:
            mock_get_user.return_value = make_user()
            MockBuilder.return_value.from_harvest.return_value = iter([])
            task_harvest_articles(
                collection_acron_list=["scl"], parent_execution_id="exec-0"
            )
        self.assertEqual(
            MockBuilder.call_args.kwargs["checkpoint"], {"scl|": {"page": 68}}
        )

    def test_continuation_without_checkpoint_does_not_start_over(self):
        self.parent.checkpoint = None
        with patch(f"{MODULE_PATH}.ArticleIteratorBuilder") as MockBuilder:
            with self.assertRaises(MissingCheckpointError):
                task_harvest_articles(
                    collection_acron_list=["scl"], parent_execution_id="exec-0"
                )
        MockBuilder.assert_not_called()
        self.assertIsInstance(self.finish_kwargs()["exception"], MissingCheckpointError)

    def test_second_continuation_of_the_same_execution_is_discarded(self):
        self.parent.continuations.exists.return_value = True
        with patch(f"{MODULE_PATH}.ArticleIteratorBuilder") as MockBuilder:
            with self.assertRaises(Ignore):
                task_harvest_articles(
                    collection_acron_list=["scl"], parent_execution_id="exec-0"
                )
        MockBuilder.assert_not_called()
        self.MockTracker.create.assert_not_called()

    def test_task_has_its_own_time_limits(self):
        self.assertEqual(
            task_harvest_articles.soft_time_limit,
            settings.RESUMABLE_TASK_SOFT_TIME_LIMIT,
        )
        self.assertEqual(
            task_harvest_articles.time_limit, settings.RESUMABLE_TASK_TIME_LIMIT
        )
        self.assertGreater(
            settings.RESUMABLE_TASK_TIME_LIMIT,
            settings.RESUMABLE_TASK_SOFT_TIME_LIMIT,
        )


class TestTaskHarvestArticlesTimeout(HarvestTestMixin, unittest.TestCase):

    def test_timeout_is_passed_to_pipeline(self):
        with patch(f"{MODULE_PATH}._get_user") as mock_get_user, patch(
            f"{MODULE_PATH}.ArticleIteratorBuilder"
        ) as MockBuilder, patch(
            f"{MODULE_PATH}.task_process_article_pipeline"
        ) as mock_pipeline:
            mock_get_user.return_value = make_user()
            MockBuilder.return_value.from_harvest.return_value = iter(
                [{"xml_url": "http://a"}]
            )

            task_harvest_articles(collection_acron_list=["scl"], timeout=7)

        self.assertEqual(
            mock_pipeline.apply_async.call_args.kwargs["kwargs"]["timeout"], 7
        )


# =======================================================================
# task_dispatch_articles
# =======================================================================
class TestTaskDispatchArticles(HarvestTestMixin, unittest.TestCase):
    def test_timeout_is_passed_to_pipeline(self):
        with patch(f"{MODULE_PATH}._get_user") as mock_get_user, patch(
            f"{MODULE_PATH}.ArticleIteratorBuilder"
        ) as MockBuilder, patch(
            f"{MODULE_PATH}.task_process_article_pipeline"
        ) as mock_pipeline:
            mock_get_user.return_value = make_user()
            builder = MockBuilder.return_value
            builder.from_pending.return_value = iter([{"article_source_id": 1}])

            task_dispatch_articles(timeout=7)

        self.assertEqual(
            mock_pipeline.apply_async.call_args.kwargs["kwargs"]["timeout"], 7
        )

    def test_dispatches_across_all_three_sources(self):
        with patch(f"{MODULE_PATH}._get_user") as mock_get_user, patch(
            f"{MODULE_PATH}.ArticleIteratorBuilder"
        ) as MockBuilder, patch(
            f"{MODULE_PATH}.task_process_article_pipeline"
        ) as mock_pipeline:
            user = make_user()
            mock_get_user.return_value = user
            builder = MockBuilder.return_value
            builder.from_pending.return_value = iter(
                [{"article_source_id": 1}, {"pp_xml_id": 2}, {"pp_xml_id": 3}]
            )

            task_dispatch_articles()

        self.assertEqual(mock_pipeline.apply_async.call_count, 3)
        dispatched_kwargs = [
            c.kwargs["kwargs"] for c in mock_pipeline.apply_async.call_args_list
        ]
        self.assertEqual(dispatched_kwargs[0]["article_source_id"], 1)
        self.assertEqual(dispatched_kwargs[1]["pp_xml_id"], 2)
        self.assertEqual(dispatched_kwargs[2]["pp_xml_id"], 3)
        for kwargs in dispatched_kwargs:
            self.assertEqual(kwargs["user_id"], user.id)
            self.assertEqual(kwargs["username"], user.username)

    def test_sources_are_passed_their_specific_status_filters(self):
        with patch(f"{MODULE_PATH}._get_user") as mock_get_user, patch(
            f"{MODULE_PATH}.ArticleIteratorBuilder"
        ) as MockBuilder, patch(f"{MODULE_PATH}.task_process_article_pipeline"):
            mock_get_user.return_value = make_user()
            builder = MockBuilder.return_value
            builder.from_pending.return_value = iter([])

            task_dispatch_articles(
                proc_status_list=["todo"],
                data_status_list=["pending"],
                failed_attribute_list=["keywords"],
                article_source_status_list=["error"],
            )

        builder.from_pending.assert_called_once_with(
            article_source_status_list=["error"],
            proc_status_list=["todo"],
            data_status_list=["pending"],
            failed_attribute_list=["keywords"],
        )

    @override_settings(RESUMABLE_TASK_PROGRESS_INTERVAL=2)
    def test_full_queue_stops_and_the_continuation_goes_on_from_the_last_id(self):
        pending = [{"article_source_id": i} for i in (9, 8, 7, 6)]
        with patch(f"{MODULE_PATH}._get_user", return_value=make_user()), patch(
            "article.controller.ArticleIteratorBuilder.from_article_source",
            return_value=iter(pending),
        ), patch(
            f"{MODULE_PATH}.task_process_article_pipeline"
        ) as mock_pipeline, patch(
            f"{MODULE_PATH}.queue_is_full", return_value=True
        ) as mock_full, patch.object(
            task_dispatch_articles, "apply_async"
        ) as mock_apply:
            task_dispatch_articles(force_update=True)

        self.assertEqual(mock_pipeline.apply_async.call_count, 2)
        # a fila é consultada a cada 2 itens, não a cada item
        mock_full.assert_called_once()
        self.assertEqual(
            self.finish_kwargs()["progress"]["checkpoint"],
            {"dispatch": {"stage": "article_source", "before_id": 8}},
        )
        kwargs = mock_apply.call_args.kwargs["kwargs"]
        self.assertEqual(kwargs["parent_execution_id"], "exec-1")
        self.assertTrue(kwargs["force_update"])
        self.assertNotIn("checkpoint", kwargs)

    def test_builder_constructed_without_harvest_only_kwargs(self):
        """
        task_dispatch_articles não usa from_harvest, então o builder é
        construído sem limit/timeout/opac_url/stop.
        """
        with patch(f"{MODULE_PATH}._get_user") as mock_get_user, patch(
            f"{MODULE_PATH}.ArticleIteratorBuilder"
        ) as MockBuilder, patch(f"{MODULE_PATH}.task_process_article_pipeline"):
            mock_get_user.return_value = make_user()
            builder = MockBuilder.return_value
            builder.from_pending.return_value = iter([])

            task_dispatch_articles(collection_acron_list=["scl"])

        _, kwargs = MockBuilder.call_args
        for absent_key in ("limit", "timeout", "opac_url", "stop"):
            self.assertNotIn(absent_key, kwargs)

    def test_get_user_failure_creates_event_and_reraises_original_exception(self):
        with patch(f"{MODULE_PATH}._get_user") as mock_get_user, patch(
            f"{MODULE_PATH}.UnexpectedEvent"
        ) as MockEvent:
            mock_get_user.side_effect = RuntimeError("boom")

            with self.assertRaisesRegex(RuntimeError, "boom"):
                task_dispatch_articles(collection_acron_list=["scl"])

        MockEvent.create.assert_called_once()

    def test_exception_after_params_assigned_creates_unexpected_event_and_reraises(
        self,
    ):
        with patch(f"{MODULE_PATH}._get_user") as mock_get_user, patch(
            f"{MODULE_PATH}.ArticleIteratorBuilder"
        ) as MockBuilder, patch(f"{MODULE_PATH}.UnexpectedEvent") as MockEvent:
            mock_get_user.return_value = make_user()
            MockBuilder.return_value.from_pending.side_effect = RuntimeError("boom")

            with self.assertRaises(RuntimeError):
                task_dispatch_articles(collection_acron_list=["scl"])

        MockEvent.create.assert_called_once()
        _, kwargs = MockEvent.create.call_args
        self.assertEqual(kwargs["action"], "task_dispatch_articles")
        self.assertEqual(kwargs["item"], "scl")


# =======================================================================
# task_process_article_pipeline
# =======================================================================
class TestTaskProcessArticlePipeline(unittest.TestCase):
    def _mock_common(self, MockArticleSource, MockPidProviderXML, mock_load_article):
        article_source = MagicMock()
        article_source.get_pid_provider_xml_id.return_value = 55
        MockArticleSource.objects.get.return_value = article_source

        pp_xml = MagicMock()
        MockPidProviderXML.objects.select_related.return_value.get.return_value = pp_xml

        article = MagicMock(
            is_classic_public=True,
            valid=True,
            pid_v3="pid-v3",
            collections=[make_collection("scl", 10)],
        )
        mock_load_article.return_value = article
        return article_source, pp_xml, article

    def test_flow_with_article_source_id(self):
        with patch(f"{MODULE_PATH}._get_user") as mock_get_user, patch(
            f"{MODULE_PATH}.ArticleSource"
        ) as MockArticleSource, patch(
            f"{MODULE_PATH}.PidProviderXML"
        ) as MockPidProviderXML, patch(
            f"{MODULE_PATH}.load_article"
        ) as mock_load_article, patch(
            f"{MODULE_PATH}.task_export_article_to_articlemeta"
        ) as mock_export:
            mock_get_user.return_value = make_user()
            article_source, pp_xml, article = self._mock_common(
                MockArticleSource, MockPidProviderXML, mock_load_article
            )

            task_process_article_pipeline(article_source_id=99)

        MockArticleSource.objects.get.assert_called_once_with(id=99)
        mock_load_article.assert_called_once()
        pp_xml.collections.set.assert_called_once_with(article.collections)
        article.check_availability.assert_called_once()
        mock_export.delay.assert_not_called()

    def test_flow_with_xml_url_creates_article_source(self):
        with patch(f"{MODULE_PATH}._get_user") as mock_get_user, patch(
            f"{MODULE_PATH}.ArticleSource"
        ) as MockArticleSource, patch(
            f"{MODULE_PATH}.Collection"
        ) as MockCollection, patch(
            f"{MODULE_PATH}.PidProviderXML"
        ) as MockPidProviderXML, patch(
            f"{MODULE_PATH}.load_article"
        ) as mock_load_article:
            mock_get_user.return_value = make_user()
            MockCollection.get.return_value = "collection-obj"
            article_source = MagicMock()
            article_source.get_pid_provider_xml_id.return_value = 55
            MockArticleSource.create_or_update.return_value = article_source
            MockPidProviderXML.objects.select_related.return_value.get.return_value = (
                MagicMock()
            )
            mock_load_article.return_value = MagicMock(
                is_classic_public=True, valid=True, collections=[]
            )

            task_process_article_pipeline(
                xml_url="http://x/y.xml",
                collection_acron="scl",
                pid="S123",
                source_date="2024-01-01",
            )

        MockArticleSource.create_or_update.assert_called_once()
        _, kwargs = MockArticleSource.create_or_update.call_args
        self.assertEqual(kwargs["url"], "http://x/y.xml")
        self.assertEqual(kwargs["pid"], "S123")
        self.assertEqual(kwargs["collection"], "collection-obj")
        MockCollection.get.assert_called_once_with("scl")

    def test_timeout_is_passed_to_article_source_and_availability(self):
        with patch(f"{MODULE_PATH}._get_user") as mock_get_user, patch(
            f"{MODULE_PATH}.ArticleSource"
        ) as MockArticleSource, patch(f"{MODULE_PATH}.Collection"), patch(
            f"{MODULE_PATH}.PidProviderXML"
        ) as MockPidProviderXML, patch(
            f"{MODULE_PATH}.load_article"
        ) as mock_load_article:
            mock_get_user.return_value = make_user()
            article_source = MagicMock()
            article_source.get_pid_provider_xml_id.return_value = 55
            MockArticleSource.create_or_update.return_value = article_source
            MockPidProviderXML.objects.select_related.return_value.get.return_value = (
                MagicMock()
            )
            article = MagicMock(
                is_classic_public=True, valid=True, collections=[make_collection()]
            )
            mock_load_article.return_value = article

            task_process_article_pipeline(
                xml_url="http://x/y.xml",
                collection_acron="scl",
                pid="S123",
                timeout=7,
            )

        self.assertEqual(
            MockArticleSource.create_or_update.call_args.kwargs["timeout"], 7
        )
        self.assertEqual(article.check_availability.call_args.kwargs["timeout"], 7)

    def test_flow_with_pp_xml_id_direct_skips_article_source(self):
        with patch(f"{MODULE_PATH}._get_user") as mock_get_user, patch(
            f"{MODULE_PATH}.ArticleSource"
        ) as MockArticleSource, patch(
            f"{MODULE_PATH}.PidProviderXML"
        ) as MockPidProviderXML, patch(
            f"{MODULE_PATH}.load_article"
        ) as mock_load_article:
            mock_get_user.return_value = make_user()
            MockPidProviderXML.objects.select_related.return_value.get.return_value = (
                MagicMock()
            )
            mock_load_article.return_value = MagicMock(
                is_classic_public=True, valid=True, collections=[]
            )

            task_process_article_pipeline(pp_xml_id=123)

        MockArticleSource.objects.get.assert_not_called()
        MockArticleSource.create_or_update.assert_not_called()
        MockPidProviderXML.objects.select_related.return_value.get.assert_called_once_with(
            id=123
        )

    def test_export_dispatched_when_classic_public_and_valid(self):
        with patch(f"{MODULE_PATH}._get_user") as mock_get_user, patch(
            f"{MODULE_PATH}.ArticleSource"
        ) as MockArticleSource, patch(
            f"{MODULE_PATH}.PidProviderXML"
        ) as MockPidProviderXML, patch(
            f"{MODULE_PATH}.load_article"
        ) as mock_load_article, patch(
            f"{MODULE_PATH}.task_export_article_to_articlemeta"
        ) as mock_export:
            user = make_user()
            mock_get_user.return_value = user
            self._mock_common(MockArticleSource, MockPidProviderXML, mock_load_article)

            task_process_article_pipeline(
                article_source_id=1,
                export_to_articlemeta=True,
                collection_acron_list=["scl"],
            )

        mock_export.delay.assert_called_once_with(
            pid_v3="pid-v3",
            collection_acron_list=["scl"],
            force_update=None,
            user_id=user.id,
            username=user.username,
        )

    def test_export_skipped_when_not_classic_public(self):
        with patch(f"{MODULE_PATH}._get_user") as mock_get_user, patch(
            f"{MODULE_PATH}.ArticleSource"
        ) as MockArticleSource, patch(
            f"{MODULE_PATH}.PidProviderXML"
        ) as MockPidProviderXML, patch(
            f"{MODULE_PATH}.load_article"
        ) as mock_load_article, patch(
            f"{MODULE_PATH}.task_export_article_to_articlemeta"
        ) as mock_export:
            mock_get_user.return_value = make_user()
            article_source, pp_xml, article = self._mock_common(
                MockArticleSource, MockPidProviderXML, mock_load_article
            )
            article.is_classic_public = False

            result = task_process_article_pipeline(
                article_source_id=1, export_to_articlemeta=True
            )

        mock_export.delay.assert_not_called()
        self.assertIsNone(result)

    def test_export_skipped_when_not_valid(self):
        with patch(f"{MODULE_PATH}._get_user") as mock_get_user, patch(
            f"{MODULE_PATH}.ArticleSource"
        ) as MockArticleSource, patch(
            f"{MODULE_PATH}.PidProviderXML"
        ) as MockPidProviderXML, patch(
            f"{MODULE_PATH}.load_article"
        ) as mock_load_article, patch(
            f"{MODULE_PATH}.task_export_article_to_articlemeta"
        ) as mock_export:
            mock_get_user.return_value = make_user()
            article_source, pp_xml, article = self._mock_common(
                MockArticleSource, MockPidProviderXML, mock_load_article
            )
            article.valid = False

            task_process_article_pipeline(
                article_source_id=1, export_to_articlemeta=True
            )

        mock_export.delay.assert_not_called()

    def test_check_availability_force_update_true_when_force_update_set(self):
        with patch(f"{MODULE_PATH}._get_user") as mock_get_user, patch(
            f"{MODULE_PATH}.ArticleSource"
        ) as MockArticleSource, patch(
            f"{MODULE_PATH}.PidProviderXML"
        ) as MockPidProviderXML, patch(
            f"{MODULE_PATH}.load_article"
        ) as mock_load_article, patch(
            f"{MODULE_PATH}.task_export_article_to_articlemeta"
        ):
            mock_get_user.return_value = make_user()
            article_source, pp_xml, article = self._mock_common(
                MockArticleSource, MockPidProviderXML, mock_load_article
            )

            task_process_article_pipeline(article_source_id=1, force_update=True)

        _, kwargs = article.check_availability.call_args
        self.assertTrue(kwargs["force_update"])

    def test_export_flag_does_not_force_availability_check(self):
        with patch(f"{MODULE_PATH}._get_user") as mock_get_user, patch(
            f"{MODULE_PATH}.ArticleSource"
        ) as MockArticleSource, patch(
            f"{MODULE_PATH}.PidProviderXML"
        ) as MockPidProviderXML, patch(
            f"{MODULE_PATH}.load_article"
        ) as mock_load_article, patch(
            f"{MODULE_PATH}.task_export_article_to_articlemeta"
        ):
            mock_get_user.return_value = make_user()
            article_source, pp_xml, article = self._mock_common(
                MockArticleSource, MockPidProviderXML, mock_load_article
            )

            task_process_article_pipeline(
                article_source_id=1, export_to_articlemeta=True, force_update=False
            )

        # export_to_articlemeta não força: check_availability decide pela
        # atualidade dos registros (Article.is_availability_outdated)
        _, kwargs = article.check_availability.call_args
        self.assertFalse(kwargs["force_update"])

    def test_check_availability_force_update_false_when_no_flags(self):
        with patch(f"{MODULE_PATH}._get_user") as mock_get_user, patch(
            f"{MODULE_PATH}.ArticleSource"
        ) as MockArticleSource, patch(
            f"{MODULE_PATH}.PidProviderXML"
        ) as MockPidProviderXML, patch(
            f"{MODULE_PATH}.load_article"
        ) as mock_load_article, patch(
            f"{MODULE_PATH}.task_export_article_to_articlemeta"
        ):
            mock_get_user.return_value = make_user()
            article_source, pp_xml, article = self._mock_common(
                MockArticleSource, MockPidProviderXML, mock_load_article
            )

            task_process_article_pipeline(
                article_source_id=1, export_to_articlemeta=False, force_update=False
            )

        _, kwargs = article.check_availability.call_args
        self.assertFalse(kwargs["force_update"])

    def test_harvested_opac_document_skips_its_collection(self):
        with patch(f"{MODULE_PATH}._get_user") as mock_get_user, patch(
            f"{MODULE_PATH}.ArticleSource"
        ) as MockArticleSource, patch(f"{MODULE_PATH}.Collection"), patch(
            f"{MODULE_PATH}.PidProviderXML"
        ) as MockPidProviderXML, patch(
            f"{MODULE_PATH}.load_article"
        ) as mock_load_article:
            mock_get_user.return_value = make_user()
            MockArticleSource.SOURCE_TYPE_OPAC = "opac"
            article_source = MagicMock(collection_id=10)
            article_source.get_pid_provider_xml_id.return_value = 55
            MockArticleSource.create_or_update.return_value = article_source
            MockPidProviderXML.objects.select_related.return_value.get.return_value = (
                MagicMock()
            )
            article = MagicMock(
                is_classic_public=True, valid=True, collections=[make_collection()]
            )
            mock_load_article.return_value = article

            task_process_article_pipeline(
                xml_url="http://x/y.xml",
                collection_acron="scl",
                pid="S123",
                is_public=True,
                document={"source_type": "opac", "is_public": True},
            )

        _, kwargs = article.check_availability.call_args
        self.assertEqual({10}, kwargs["published_collection_ids"])

    def test_reprocessing_article_source_checks_all_urls(self):
        with patch(f"{MODULE_PATH}._get_user") as mock_get_user, patch(
            f"{MODULE_PATH}.ArticleSource"
        ) as MockArticleSource, patch(
            f"{MODULE_PATH}.PidProviderXML"
        ) as MockPidProviderXML, patch(
            f"{MODULE_PATH}.load_article"
        ) as mock_load_article, patch(
            f"{MODULE_PATH}.task_export_article_to_articlemeta"
        ):
            mock_get_user.return_value = make_user()
            MockArticleSource.SOURCE_TYPE_OPAC = "opac"
            article_source, pp_xml, article = self._mock_common(
                MockArticleSource, MockPidProviderXML, mock_load_article
            )

            task_process_article_pipeline(article_source_id=1)

        _, kwargs = article.check_availability.call_args
        self.assertEqual(set(), kwargs["published_collection_ids"])

    def _run_multi_collection(self, article, **kwargs):
        with patch(f"{MODULE_PATH}._get_user") as mock_get_user, patch(
            f"{MODULE_PATH}.ArticleSource"
        ) as MockArticleSource, patch(
            f"{MODULE_PATH}.PidProviderXML"
        ) as MockPidProviderXML, patch(
            f"{MODULE_PATH}.load_article"
        ) as mock_load_article, patch(
            f"{MODULE_PATH}.UnexpectedEvent"
        ) as MockEvent, patch(
            f"{MODULE_PATH}.task_export_article_to_articlemeta"
        ) as mock_export:
            user = make_user()
            mock_get_user.return_value = user
            self._mock_common(MockArticleSource, MockPidProviderXML, mock_load_article)
            mock_load_article.return_value = article
            task_process_article_pipeline(article_source_id=1, **kwargs)
        return user, mock_export, MockEvent

    def _multi_collection_article(self):
        scl = make_collection("scl", 10)
        spa = make_collection("spa", 20)
        article = MagicMock(
            is_classic_public=True, valid=True, pid_v3="pid-v3", collections=[scl, spa]
        )
        return article, scl, spa

    def test_check_availability_called_once_per_collection(self):
        article, scl, spa = self._multi_collection_article()

        self._run_multi_collection(article)

        collections = [
            c.kwargs["collection"] for c in article.check_availability.call_args_list
        ]
        self.assertEqual([scl, spa], collections)

    def test_export_dispatched_once_per_collection(self):
        article, scl, spa = self._multi_collection_article()

        user, mock_export, _ = self._run_multi_collection(
            article, export_to_articlemeta=True
        )

        self.assertEqual(
            mock_export.delay.call_args_list,
            [
                call(
                    pid_v3="pid-v3",
                    collection_acron_list=[acron3],
                    force_update=None,
                    user_id=user.id,
                    username=user.username,
                )
                for acron3 in ("scl", "spa")
            ],
        )

    def test_export_skipped_for_collection_where_classic_not_available(self):
        article, scl, spa = self._multi_collection_article()
        article.classic_available.side_effect = lambda acrons: MagicMock(
            exists=MagicMock(return_value=acrons == ["spa"])
        )

        _, mock_export, _ = self._run_multi_collection(
            article, export_to_articlemeta=True
        )

        mock_export.delay.assert_called_once()
        self.assertEqual(
            ["spa"], mock_export.delay.call_args.kwargs["collection_acron_list"]
        )

    def test_collection_acron_list_restricts_collections(self):
        article, scl, spa = self._multi_collection_article()

        _, mock_export, _ = self._run_multi_collection(
            article, export_to_articlemeta=True, collection_acron_list=["spa"]
        )

        article.check_availability.assert_called_once()
        self.assertEqual(spa, article.check_availability.call_args.kwargs["collection"])
        mock_export.delay.assert_called_once()

    def test_failure_in_one_collection_does_not_stop_others(self):
        article, scl, spa = self._multi_collection_article()
        article.check_availability.side_effect = [RuntimeError("boom"), True]

        _, mock_export, MockEvent = self._run_multi_collection(
            article, export_to_articlemeta=True
        )

        MockEvent.create.assert_called_once()
        self.assertEqual(
            "article.tasks._process_article_in_collection",
            MockEvent.create.call_args.kwargs["action"],
        )
        mock_export.delay.assert_called_once()
        self.assertEqual(
            ["spa"], mock_export.delay.call_args.kwargs["collection_acron_list"]
        )

    def test_generic_exception_is_logged_and_reraised(self):
        with patch(f"{MODULE_PATH}._get_user") as mock_get_user, patch(
            f"{MODULE_PATH}.UnexpectedEvent"
        ) as MockEvent:
            mock_get_user.side_effect = RuntimeError("boom")

            with self.assertRaisesRegex(RuntimeError, "boom"):
                task_process_article_pipeline(xml_url="http://x")

        MockEvent.create.assert_called_once()

    def test_missing_collection_acron_validation_error_is_logged_and_reraised(self):
        with patch(f"{MODULE_PATH}._get_user") as mock_get_user, patch(
            f"{MODULE_PATH}.UnexpectedEvent"
        ) as MockEvent:
            mock_get_user.return_value = make_user()

            with self.assertRaisesRegex(ValueError, "collection_acron is required"):
                task_process_article_pipeline(xml_url="http://x", pid="S1")

        MockEvent.create.assert_called_once()
        _, kwargs = MockEvent.create.call_args
        self.assertIn("collection_acron is required", str(kwargs["exception"]))

    def test_no_entry_point_validation_error_is_logged_and_reraised(self):
        with patch(f"{MODULE_PATH}._get_user") as mock_get_user, patch(
            f"{MODULE_PATH}.UnexpectedEvent"
        ) as MockEvent:
            mock_get_user.return_value = make_user()

            with self.assertRaisesRegex(ValueError, "No valid entry point"):
                task_process_article_pipeline()

        MockEvent.create.assert_called_once()
        _, kwargs = MockEvent.create.call_args
        self.assertIn("No valid entry point", str(kwargs["exception"]))


class TestTaskExportArticleToArticleMeta(unittest.TestCase):
    def test_export_failure_creates_event_with_action_and_article_item(self):
        article = MagicMock(spec=Article)
        article.__str__.return_value = "S123456789"

        with patch(f"{MODULE_PATH}.Article.objects.get", return_value=article), patch(
            f"{MODULE_PATH}._get_user", return_value=make_user()
        ), patch(
            f"{MODULE_PATH}.controller.export_article_to_articlemeta",
            side_effect=RuntimeError("boom"),
        ), patch(
            f"{MODULE_PATH}.UnexpectedEvent"
        ) as MockEvent:
            task_export_article_to_articlemeta(
                pid_v3="S123456789",
                collection_acron_list=["scl"],
                force_update=True,
            )

        MockEvent.create.assert_called_once()
        _, kwargs = MockEvent.create.call_args
        self.assertEqual(
            kwargs["action"],
            "article.tasks.task_export_article_to_articlemeta",
        )
        self.assertEqual(kwargs["item"], "S123456789")
        self.assertEqual(
            kwargs["detail"],
            {
                "collection_acron_list": ["scl"],
                "pid_v3": "S123456789",
                "force_update": True,
            },
        )


if __name__ == "__main__":
    unittest.main()
