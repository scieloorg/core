from django import forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from core.forms import CoreAdminModelForm


class DOIDepositForm(CoreAdminModelForm):
    """
    Form do depósito de DOI.

    Só pode realizar ou alterar o depósito o usuário vinculado a uma conta
    Crossref ativa autorizada no prefixo do depósito (ou superusuário). A
    conta informada deve ser autorizada no prefixo.
    """

    def clean(self):
        cleaned_data = super().clean()
        # Evita importação circular
        from doi_manager.models import CrossrefAccount

        prefix = cleaned_data.get("crossref_configuration")
        account = cleaned_data.get("crossref_account")
        user = self.for_user

        if not prefix:
            raise ValidationError({"crossref_configuration": _("Inform the DOI prefix")})

        if not CrossrefAccount.user_can_deposit(user, prefix):
            raise ValidationError(
                _(
                    "You are not linked to a Crossref account allowed to "
                    "deposit DOI with the prefix %(prefix)s"
                )
                % {"prefix": prefix}
            )

        if account:
            if not account.is_active or not account.prefixes.filter(pk=prefix.pk).exists():
                raise ValidationError(
                    {
                        "crossref_account": _(
                            "The Crossref account is not allowed to deposit DOI "
                            "with the prefix %(prefix)s"
                        )
                        % {"prefix": prefix}
                    }
                )
            if not user.is_superuser and not account.users.filter(pk=user.pk).exists():
                raise ValidationError(
                    {"crossref_account": _("You are not linked to this Crossref account")}
                )
        return cleaned_data

    def save(self, commit=True):
        if self.instance.deposited_by_id is None and self.for_user:
            self.instance.deposited_by = self.for_user
        return super().save(commit=commit)


class DOIInvoiceForm(CoreAdminModelForm):
    """
    Form da fatura de DOI: enquanto a fatura é rascunho, recalcula linhas e
    total ao salvar (ver DOIInvoice.calculate). Faturas emitidas ou pagas
    não são recalculadas.
    """

    def clean(self):
        cleaned_data = super().clean()
        # Evita importação circular
        from doi_manager import choices
        from doi_manager.models import DOIInvoice

        if cleaned_data.get("status", choices.INVOICE_STATUS_DRAFT) != choices.INVOICE_STATUS_DRAFT:
            return cleaned_data

        depositor = cleaned_data.get("depositor")
        start_date = cleaned_data.get("start_date")
        end_date = cleaned_data.get("end_date")
        if not (depositor and start_date and end_date):
            return cleaned_data

        missing = DOIInvoice(
            depositor=depositor, start_date=start_date, end_date=end_date
        ).get_missing_fees()
        if missing:
            raise ValidationError(
                _("Register the DOI registration fee for: %(items)s")
                % {
                    "items": ", ".join(
                        f"{record_type} ({date})" for record_type, date in missing
                    )
                }
            )
        return cleaned_data

    def save(self, commit=True):
        # Evita importação circular
        from doi_manager import choices

        instance = super().save(commit=commit)
        if commit and instance.status == choices.INVOICE_STATUS_DRAFT:
            instance.calculate(self.for_user)
        return instance


MODE_PENDING = "pending"
MODE_REPROCESS = "reprocess"


class DOIDepositRequestForm(forms.Form):
    """
    Disparo manual do depósito (como a página deposit_request do
    doi_request): lista de artigos por PID v2 (ou PID v3 ou DOI), para
    depositar pela primeira vez ou reprocessar. Sem prefixo informado, o
    prefixo de cada artigo vem do histórico de prefixos do periódico
    """

    identifiers = forms.CharField(
        label=_("Articles"),
        widget=forms.Textarea(attrs={"rows": 10}),
        help_text=_("PID v2 (or PID v3 or DOI), one per line or separated by spaces or commas"),
    )
    mode = forms.ChoiceField(
        label=_("Mode"),
        choices=[
            (MODE_PENDING, _("Deposit only DOI not yet deposited with success")),
            (MODE_REPROCESS, _("Reprocess: deposit again even if already deposited")),
        ],
        initial=MODE_PENDING,
        widget=forms.RadioSelect,
    )
    crossref_configuration = forms.ModelChoiceField(
        label=_("DOI prefix"),
        queryset=None,
        required=False,
        help_text=_("Optional: by default, the DOI prefix history of the journal of each article"),
    )

    max_identifiers = 1000

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        # Evita importação circular
        from doi_manager.deposit import get_prefixes_user_can_deposit

        self.fields["crossref_configuration"].queryset = get_prefixes_user_can_deposit(
            user
        ).order_by("prefix")

    def clean_identifiers(self):
        identifiers = []
        for value in self.cleaned_data["identifiers"].replace(",", " ").split():
            if value not in identifiers:
                identifiers.append(value)
        if not identifiers:
            raise ValidationError(_("Inform at least one article"))
        if len(identifiers) > self.max_identifiers:
            raise ValidationError(
                _("Inform at most %(n)s articles") % {"n": self.max_identifiers}
            )
        return identifiers

    @property
    def skip_deposited(self):
        return self.cleaned_data.get("mode") != MODE_REPROCESS
