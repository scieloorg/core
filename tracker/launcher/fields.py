"""
Campos do formulário de disparo de uma task (ver ``tracker.launcher``).

Cada ``Field`` descreve um parâmetro da task: como aparece no formulário e
como o valor enviado vira o argumento da task.
"""

from dataclasses import dataclass
from datetime import date

from django import forms
from django.utils.translation import gettext_lazy as _

BOOL = "bool"
TEXT = "text"
# texto com valores separados por vírgula ou ponto e vírgula -> lista
LIST = "list"
# ano com 4 dígitos
YEAR = "year"
# data -> texto AAAA-MM-DD
DATE = "date"
INT = "int"
CHOICE = "choice"
MULTIPLE_CHOICE = "multiple_choice"


def split_values(value):
    """``"b; a, b"`` -> ``["a", "b"]``"""
    return sorted(
        {v.strip() for v in (value or "").replace(";", ",").split(",") if v.strip()}
    )


@dataclass(frozen=True)
class Field:
    """
    ``choices``: função sem argumentos que devolve ``[(valor, rótulo), ...]``,
    chamada a cada formulário (``CHOICE`` e ``MULTIPLE_CHOICE``).
    ``empty_label``: rótulo da opção vazia de ``CHOICE``.
    ``destructive``: o campo apaga registros (o formulário avisa).
    """

    kind: str
    label: str
    help_text: str = ""
    initial: object = None
    max_length: int = None
    choices: object = None
    empty_label: str = None
    destructive: bool = False

    def build(self):
        """Novo ``forms.Field``."""
        options = {"label": self.label, "required": False, "help_text": self.help_text}
        if self.kind == BOOL:
            return forms.BooleanField(initial=bool(self.initial), **options)
        if self.kind == DATE:
            return forms.DateField(
                initial=self.initial,
                widget=forms.DateInput(attrs={"type": "date"}),
                **options,
            )
        if self.kind == INT:
            return forms.IntegerField(min_value=1, initial=self.initial, **options)
        if self.kind == CHOICE:
            choices = list(self.choices()) if self.choices else []
            if self.empty_label is not None:
                choices = [("", self.empty_label)] + choices
            return forms.ChoiceField(choices=choices, initial=self.initial, **options)
        if self.kind == MULTIPLE_CHOICE:
            return forms.MultipleChoiceField(
                choices=list(self.choices()) if self.choices else [],
                widget=forms.CheckboxSelectMultiple,
                initial=self.initial,
                **options,
            )
        max_length = 4 if self.kind == YEAR else self.max_length
        return forms.CharField(max_length=max_length, initial=self.initial, **options)

    def error(self, value):
        """Mensagem de erro do valor enviado, ou None."""
        if self.kind == YEAR:
            value = (value or "").strip()
            if value and not (value.isdigit() and len(value) == 4):
                return _("Use 4 digits (YYYY)")
        return None

    def to_task_value(self, value):
        """Valor enviado -> argumento da task (vazio vira None ou False)."""
        if self.kind == BOOL:
            return bool(value)
        if self.kind == LIST:
            return split_values(value) or None
        if isinstance(value, date):
            return value.isoformat()
        if isinstance(value, (list, tuple)):
            return list(value) or None
        if isinstance(value, str):
            return value.strip() or None
        return value
