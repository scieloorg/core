from django import forms
from django.utils.translation import gettext_lazy as _

from core.forms import CoreAdminModelForm


class JournalAcronInput(forms.TextInput):
    class Media:
        js = ["journal/js/scielojournal_form.js"]


class SciELOJournalModelForm(CoreAdminModelForm):
    def clean(self):
        cleaned_data = super().clean()
        model = self._meta.model
        journal = cleaned_data.get("journal")
        acron = (cleaned_data.get("journal_acron") or "").strip().lower() or None
        cleaned_data["journal_acron"] = acron

        # não confia no valor enviado; na edição mantém o valor gravado
        issn = self.instance.issn_scielo or model.get_issn_scielo_from_journal(journal)
        cleaned_data["issn_scielo"] = issn

        for field in ("journal", "collection"):
            if not cleaned_data.get(field):
                self.add_error(field, _("This field is required."))
        # histórico: InlinePanel(min_num=1); acrônimo e ISSN únicos na
        # coleção: UniqueConstraint de SciELOJournal
        return cleaned_data
