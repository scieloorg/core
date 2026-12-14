"""
Interface web do admin para disparar tasks Celery com um formulário
(item "Executar tarefas" no menu de tarefas, só para superusuários).

- ``fields``: os campos do formulário (``Field``);
- ``registry``: ``LaunchableTask``, ``Section`` e ``register``; cada app
  registra as suas tasks em ``<app>/task_launcher.py``;
- ``forms``, ``views`` e ``urls``: o formulário, a lista das tasks com as
  últimas execuções (``TaskTracker``) e o disparo.
"""

from tracker.launcher.fields import Field
from tracker.launcher.registry import LaunchableTask, Section, register

__all__ = ["Field", "LaunchableTask", "Section", "register"]
