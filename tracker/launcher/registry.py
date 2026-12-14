"""
Registro das tasks que podem ser disparadas pela interface web do admin
(menu "Executar tarefas", ver ``tracker.launcher``).

Cada app registra as suas no módulo ``<app>/task_launcher.py``, que é
carregado na primeira consulta ao registro::

    from tracker.launcher import LaunchableTask, Section, register

    register(
        LaunchableTask(
            key="publish_issues",
            task_path="proc.tasks.task_publish_issues",
            ...
        ),
    )
"""

from dataclasses import dataclass, field

from django.utils.module_loading import autodiscover_modules, import_string

from tracker.execution import CONTINUATION_PARAMS

# módulo de cada app com as tasks a registrar
LAUNCHER_MODULE = "task_launcher"
# parâmetros preenchidos pela view com o usuário logado
USER_PARAMS = ("user_id", "username")
# parâmetros da assinatura que nunca aparecem no formulário:
# ``CONTINUATION_PARAMS`` (checkpoint, parent_execution_id) só a continuação
# automática de uma execução recebe (ver tracker.execution.resumable)
SIGNATURE_ONLY_PARAMS = USER_PARAMS + CONTINUATION_PARAMS


class DuplicatedTaskKeyError(Exception): ...


@dataclass(frozen=True)
class Section:
    """Grupo de campos do formulário; ``warning`` aparece antes dos campos."""

    label: str
    field_names: tuple
    warning: str = None


@dataclass(frozen=True)
class LaunchableTask:
    """
    - ``task_path``: a task Celery a chamar;
    - ``fields``: ``{parâmetro: tracker.launcher.fields.Field}``, de onde
      saem os campos usados em ``sections``;
    - ``children``: tasks que ela agenda (só informativo);
    - ``tracker_names``: nomes que ela (ou a primeira filha) registra no
      ``TaskTracker``, para mostrar as últimas execuções;
    - ``hidden_params``: parâmetros da assinatura fora do formulário, com o
      motivo (exceto ``SIGNATURE_ONLY_PARAMS``).
    """

    key: str
    task_path: str
    group: str
    label: str
    description: str
    fields: dict
    sections: tuple
    children: tuple = ()
    tracker_names: tuple = ()
    hidden_params: dict = field(default_factory=dict)

    @property
    def task(self):
        return import_string(self.task_path)

    @property
    def field_names(self):
        return [name for section in self.sections for name in section.field_names]

    def build_form(self, *args, **kwargs):
        from tracker.launcher.forms import LaunchTaskForm

        return LaunchTaskForm(self, *args, **kwargs)


_registry = {}
_discovered = []


def register(*tasks):
    for task in tasks:
        if task.key in _registry and _registry[task.key] != task:
            raise DuplicatedTaskKeyError(task.key)
        _registry[task.key] = task


def _discover():
    if not _discovered:
        _discovered.append(True)
        autodiscover_modules(LAUNCHER_MODULE)


def get_tasks():
    _discover()
    return list(_registry.values())


def get_task(key):
    _discover()
    return _registry.get(key)
