"""
Testes de ``tracker.execution.dispatch``: espera do broker e limite da fila.
"""

from unittest.mock import MagicMock, patch

from celery.exceptions import SoftTimeLimitExceeded
from django.test import SimpleTestCase, override_settings
from kombu.exceptions import OperationalError

from tracker.execution.dispatch import (
    BrokerUnavailableError,
    queue_is_full,
    queue_length,
    send_waiting_for_broker,
)


@override_settings(BROKER_MAX_WAIT=60, BROKER_RETRY_INTERVAL=5)
@patch("tracker.execution.dispatch.time.sleep")
class SendWaitingForBrokerTest(SimpleTestCase):
    def test_sends_once_when_the_broker_is_up(self, mock_sleep):
        send = MagicMock(return_value="result")
        on_recovery = MagicMock()
        self.assertEqual(
            send_waiting_for_broker(send, 1, on_recovery=on_recovery, a=2), "result"
        )
        send.assert_called_once_with(1, a=2)
        mock_sleep.assert_not_called()
        on_recovery.assert_not_called()

    def test_waits_until_the_broker_is_back(self, mock_sleep):
        send = MagicMock(
            side_effect=[OperationalError("x"), OperationalError("x"), "result"]
        )
        on_recovery = MagicMock()
        self.assertEqual(
            send_waiting_for_broker(send, on_recovery=on_recovery), "result"
        )
        self.assertEqual(mock_sleep.call_count, 2)
        on_recovery.assert_called_once()
        self.assertIn("waited_seconds", on_recovery.call_args.args[0])

    @override_settings(BROKER_MAX_WAIT=0)
    def test_gives_up_after_the_maximum_wait(self, mock_sleep):
        send = MagicMock(side_effect=OperationalError("x"))
        with self.assertRaises(BrokerUnavailableError):
            send_waiting_for_broker(send)
        send.assert_called_once()

    def test_other_errors_are_not_retried(self, mock_sleep):
        send = MagicMock(side_effect=TypeError("x"))
        with self.assertRaises(TypeError):
            send_waiting_for_broker(send)
        mock_sleep.assert_not_called()

    def test_soft_time_limit_ends_the_wait(self, mock_sleep):
        mock_sleep.side_effect = SoftTimeLimitExceeded()
        with self.assertRaises(SoftTimeLimitExceeded):
            send_waiting_for_broker(MagicMock(side_effect=OperationalError("x")))


class ChannelError(Exception): ...


def _task(**queue_declare):
    task = MagicMock()
    task.name = "task_x"
    connection = task.app.connection_for_write.return_value.__enter__.return_value
    connection.channel_errors = (ChannelError,)
    connection.connection_errors = (ConnectionError,)
    connection.default_channel.queue_declare = MagicMock(**queue_declare)
    return task


class QueueLengthTest(SimpleTestCase):
    def test_number_of_messages(self):
        task = _task(return_value=MagicMock(message_count=7))
        self.assertEqual(queue_length(task), 7)

    def test_missing_queue_is_empty(self):
        self.assertEqual(queue_length(_task(side_effect=ChannelError())), 0)

    def test_unknown_when_the_broker_is_down(self):
        self.assertIsNone(queue_length(_task(side_effect=ConnectionError())))
        self.assertIsNone(queue_length(_task(side_effect=OperationalError())))

    def test_queue_is_full(self):
        task = _task(return_value=MagicMock(message_count=7))
        for limit, expected in ((7, True), (8, False), (0, False)):
            with self.subTest(limit=limit), override_settings(MAX_QUEUE_LENGTH=limit):
                self.assertIs(queue_is_full(task), expected)

    @override_settings(MAX_QUEUE_LENGTH=1)
    def test_queue_is_not_full_when_the_broker_is_down(self):
        self.assertFalse(queue_is_full(_task(side_effect=ConnectionError())))
