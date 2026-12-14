from django import forms


class LaunchTaskForm(forms.Form):
    """Formulário montado a partir de ``LaunchableTask.sections``."""

    def __init__(self, launchable_task, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.launchable_task = launchable_task
        for name in launchable_task.field_names:
            spec = launchable_task.fields[name]
            form_field = spec.build()
            if spec.destructive:
                form_field.widget.attrs["data-destructive"] = "true"
            self.fields[name] = form_field

    @property
    def sections(self):
        """[(section, [BoundField, ...]), ...] para o template."""
        return [
            (section, [self[name] for name in section.field_names])
            for section in self.launchable_task.sections
        ]

    def clean(self):
        cleaned = super().clean()
        for name in self.fields:
            message = self.launchable_task.fields[name].error(cleaned.get(name))
            if message:
                self.add_error(name, message)
        return cleaned

    def task_kwargs(self):
        """Parâmetros da task (sem ``user_id``/``username``)."""
        fields = self.launchable_task.fields
        return {
            name: fields[name].to_task_value(self.cleaned_data.get(name))
            for name in self.launchable_task.field_names
        }

