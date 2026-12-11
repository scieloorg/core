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
        collection = cleaned_data.get("collection")
        acron = (cleaned_data.get("journal_acron") or "").strip().lower() or None
        cleaned_data["journal_acron"] = acron

        # não confia no valor enviado; na edição mantém o valor gravado
        issn = self.instance.issn_scielo or model.get_issn_scielo_from_journal(journal)
        cleaned_data["issn_scielo"] = issn

        for field in ("journal", "collection"):
            if not cleaned_data.get(field):
                self.add_error(field, _("This field is required."))

        history = self.formsets.get("journal_history")
        if history is not None and not any(
            (f.instance.pk or f.has_changed())
            and not ("DELETE" in f.fields and f["DELETE"].value())
            for f in history.forms
        ):
            self.add_error(None, _("Add at least one event to the journal history."))
        if not collection:
            return cleaned_data

        others = model.objects.filter(collection=collection).exclude(pk=self.instance.pk)
        if acron and others.filter(journal_acron=acron).exists():
            self.add_error(
                "journal_acron",
                _("Acronym {} is already used in collection {}.").format(acron, collection),
            )
        if issn and others.filter(issn_scielo=issn).exists():
            self.add_error(
                "collection",
                _("ISSN {} is already registered in collection {}.").format(issn, collection),
            )
        return cleaned_data
