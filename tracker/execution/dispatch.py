"""
Envio de tasks ao broker (Redis) tolerante a indisponibilidades.

- ``send_waiting_for_broker``: envia a mensagem e, se o broker estiver fora do
  ar (reiniciando, carregando os dados, recusando gravação), espera e tenta de
  novo. As tentativas do próprio Celery duram poucos segundos, menos do que o
  Redis leva para reiniciar. É para tasks longas: não usar em requisições web,
  que ficariam presas durante a espera.
- ``queue_is_full``: diz se a fila de uma task passou do limite, para que quem
  a alimenta possa parar.
"""

import logging
import time

from django.conf import settings
from kombu.exceptions import OperationalError


class BrokerUnavailableError(Exception):
    """O broker não voltou dentro de ``BROKER_MAX_WAIT``."""


def send_waiting_for_broker(send, *args, on_recovery=None, **kwargs):
    """
    Executa ``send(*args, **kwargs)`` (ex.: ``task_x.delay``), esperando o
    broker voltar por até ``settings.BROKER_MAX_WAIT`` segundos.

    ``on_recovery``: função chamada com um dict (``operation`` e
    ``waited_seconds``) se foi preciso esperar e o envio deu certo; ex.:
    ``TaskExecution.add_event``.
    """
    started = time.monotonic()
    waited = False
    while True:
        try:
            result = send(*args, **kwargs)
            break
        except OperationalError as e:
            elapsed = time.monotonic() - started
            if elapsed >= settings.BROKER_MAX_WAIT:
                raise BrokerUnavailableError(
                    f"Message broker unavailable for {elapsed:.0f}s: {e}"
                ) from e
            logging.warning(f"Message broker unavailable, waiting: {e}")
            waited = True
            time.sleep(settings.BROKER_RETRY_INTERVAL)
    if waited and on_recovery:
        on_recovery(
            {
                "operation": "Message broker unavailable: waited and resumed",
                "waited_seconds": round(time.monotonic() - started, 1),
            }
        )
    return result


def queue_length(task):
    """
    Número de mensagens à espera na fila de ``task`` ou None se não for
    possível consultar o broker.
    """
    queue = task.app.amqp.router.route({}, task.name)["queue"].name
    with task.app.connection_for_write() as connection:
        try:
            return connection.default_channel.queue_declare(
                queue=queue, passive=True
            ).message_count
        except connection.channel_errors:
            # no Redis, uma fila vazia não existe
            return 0
        except (OperationalError, *connection.connection_errors) as e:
            logging.warning(f"Unable to get the length of the queue {queue}: {e}")
            return None


def queue_is_full(task):
    """
    True se a fila de ``task`` tem ``settings.MAX_QUEUE_LENGTH`` mensagens ou
    mais (0 desliga o limite). Com o broker fora do ar, retorna False: a
    indisponibilidade é tratada no envio.
    """
    if not settings.MAX_QUEUE_LENGTH:
        return False
    return (queue_length(task) or 0) >= settings.MAX_QUEUE_LENGTH
