"""
Testes de ``tracker.launcher``: campos, registro e formulário. As views e o
menu são testados com as tasks que cada app registra
(``<app>/tests/test_task_launcher.py``).
"""

from unittest.mock import patch

from django.test import SimpleTestCase

from tracker.launcher import Field, LaunchableTask, Section
from tracker.launcher.fields import (
    BOOL,
    CHOICE,
    DATE,
    INT,
    LIST,
    MULTIPLE_CHOICE,
    TEXT,
    YEAR,
    split_values,
)
from tracker.launcher import registry
from tracker.launcher.registry import DuplicatedTaskKeyError, register


def color_choices():
    return [("blue", "Blue"), ("red", "Red")]


FIELDS = {
    "name": Field(TEXT, "Name", max_length=5),
    "names": Field(LIST, "Names"),
    "year": Field(YEAR, "Year"),
    "since": Field(DATE, "Since"),
    "limit": Field(INT, "Limit"),
    "color": Field(CHOICE, "Color", choices=color_choices, empty_label="Any"),
    "colors": Field(MULTIPLE_CHOICE, "Colors", choices=color_choices),
    "force": Field(BOOL, "Force"),
    "delete": Field(BOOL, "Delete", destructive=True),
}

TASK = LaunchableTask(
    key="tracker_test_task",
    task_path="tracker.tasks.task_test",
    group="Tests",
    label="Test task",
    description="",
    fields=FIELDS,
    sections=(
        Section("Scope", ("name", "names", "year", "since", "limit", "color", "colors")),
        Section("Options", ("force", "delete"), warning="Deletes records"),
    ),
)


class SplitValuesTest(SimpleTestCase):
    def test_splits_by_comma_and_semicolon_without_repetition(self):
        self.assertEqual(split_values("b; a, b ,"), ["a", "b"])
        self.assertEqual(split_values(None), [])


class LaunchTaskFormTest(SimpleTestCase):
    def test_empty_form_gives_empty_values(self):
        form = TASK.build_form(data={})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(
            form.task_kwargs(),
            {
                "name": None,
                "names": None,
                "year": None,
                "since": None,
                "limit": None,
                "color": None,
                "colors": None,
                "force": False,
                "delete": False,
            },
        )

    def test_values_are_converted(self):
        form = TASK.build_form(
            data={
                "name": " abc ",
                "names": "x; y, x",
                "year": "2020",
                "since": "2024-01-31",
                "limit": "3",
                "color": "red",
                "colors": ["blue", "red"],
                "force": "on",
            }
        )
        self.assertTrue(form.is_valid(), form.errors)
        kwargs = form.task_kwargs()
        self.assertEqual(kwargs["name"], "abc")
        self.assertEqual(kwargs["names"], ["x", "y"])
        self.assertEqual(kwargs["year"], "2020")
        self.assertEqual(kwargs["since"], "2024-01-31")
        self.assertEqual(kwargs["limit"], 3)
        self.assertEqual(kwargs["color"], "red")
        self.assertEqual(kwargs["colors"], ["blue", "red"])
        self.assertIs(kwargs["force"], True)

    def test_invalid_values(self):
        form = TASK.build_form(
            data={
                "name": "too long",
                "year": "20",
                "since": "2024-02-31",
                "limit": "0",
                "color": "green",
            }
        )
        self.assertFalse(form.is_valid())
        self.assertEqual(
            set(form.errors), {"name", "year", "since", "limit", "color"}
        )

    def test_choice_offers_the_empty_option(self):
        form = TASK.build_form()
        self.assertEqual(form.fields["color"].choices[0], ("", "Any"))
        self.assertEqual(len(form.fields["colors"].choices), 2)

    def test_sections_and_destructive_fields(self):
        form = TASK.build_form()
        (scope, scope_fields), (options, option_fields) = form.sections
        self.assertEqual(scope.label, "Scope")
        self.assertEqual([f.name for f in option_fields], ["force", "delete"])
        self.assertEqual(options.warning, "Deletes records")
        self.assertEqual(
            form.fields["delete"].widget.attrs.get("data-destructive"), "true"
        )


class RegistryTest(SimpleTestCase):
    def setUp(self):
        # não deixa a task de teste no registro
        patcher = patch.dict(registry._registry)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_same_key_for_another_task_is_refused(self):
        register(TASK)
        register(TASK)  # a mesma task de novo não é erro
        other = LaunchableTask(
            key=TASK.key,
            task_path="tracker.tasks.other",
            group="Tests",
            label="Other",
            description="",
            fields=FIELDS,
            sections=(),
        )
        with self.assertRaises(DuplicatedTaskKeyError):
            register(other)
