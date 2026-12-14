from django import forms
from django.utils.translation import gettext_lazy as _

from core.forms import CoreAdminModelForm


class IssueForm(CoreAdminModelForm):
    """
    Form do Issue (criação e edição).

    - year é obrigatório, pois compõe o PID das chaves legadas (AMIssue),
      criadas ao salvar o formulário.
    - journal é obrigatório e é preciso informar volume ou number.

    Na edição, journal, volume e number são somente leitura (excluídos do
    form) e, por isso, só são validados quando estão presentes no form.
    """

    def clean_year(self):
        year = (self.cleaned_data.get("year") or "").strip()
        if not year:
            raise forms.ValidationError(
                _("Year is required to create the legacy keys (PID) of the issue.")
            )
        return year

    def clean_journal(self):
        journal = self.cleaned_data.get("journal")
        if not journal:
            raise forms.ValidationError(_("Journal is required."))
        return journal

    def clean(self):
        cleaned_data = super().clean()
        if "volume" in self.fields and "number" in self.fields:
            volume = (cleaned_data.get("volume") or "").strip()
            number = (cleaned_data.get("number") or "").strip()
            if not volume and not number:
                message = _("Inform volume or number.")
                self.add_error("volume", message)
                self.add_error("number", message)
        return cleaned_data
