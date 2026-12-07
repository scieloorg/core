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
