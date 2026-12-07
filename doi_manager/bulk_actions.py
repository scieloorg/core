"""
Ações em lote na lista de depósitos de DOI: selecionar depósitos para
depositar de novo (reprocessar) ou para consultar o resultado na Crossref.

Só entram os depósitos do escopo do usuário em prefixos em que ele pode
depositar (conta Crossref vinculada ou superusuário). "Selecionar todos"
não é aceito, para não reprocessar registros fora dos filtros da lista.
"""
from django.db import transaction
from django.utils.functional import cached_property
from django.utils.translation import gettext_lazy as _
from django.utils.translation import ngettext
from wagtail.snippets.bulk_actions.snippet_bulk_action import SnippetBulkAction

from doi_manager import choices
from doi_manager.models import CrossrefAccount, DOIDeposit
from doi_manager.permissions import filter_by_user
from doi_manager.views import DEPOSIT_JOURNAL_LOOKUP, DEPOSIT_USER_LOOKUP


class DOIDepositBulkAction(SnippetBulkAction):
    models = [DOIDeposit]
    template_name = "doi_manager/bulk_actions/confirm.html"
    confirmation_message = ""

    def get_all_objects_in_listing_query(self, parent_id):
        return DOIDeposit.objects.none()

    @cached_property
    def allowed_ids(self):
        return set(
            filter_by_user(
                DOIDeposit.objects.all(),
                self.request.user,
                DEPOSIT_JOURNAL_LOOKUP,
                DEPOSIT_USER_LOOKUP,
            ).values_list("pk", flat=True)
        )

    @cached_property
    def prefixes_with_permission(self):
        return {}

    def user_can_deposit(self, crossref_configuration):
        key = crossref_configuration.pk if crossref_configuration else None
        if key not in self.prefixes_with_permission:
            self.prefixes_with_permission[key] = CrossrefAccount.user_can_deposit(
                self.request.user, crossref_configuration
            )
        return self.prefixes_with_permission[key]

    def is_applicable(self, deposit):
        return True

    def check_perm(self, deposit):
        return (
            deposit.pk in self.allowed_ids
            and self.user_can_deposit(deposit.crossref_configuration)
            and self.is_applicable(deposit)
        )

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            confirmation_message=self.confirmation_message, **kwargs
        )


class DepositAgainBulkAction(DOIDepositBulkAction):
    display_name = _("Deposit again")
    action_type = "doi_deposit_again"
    aria_label = _("Deposit again the articles of the selected deposits")
    action_priority = 10
    confirmation_message = _(
        "A new deposit will be created and sent to Crossref for the article "
        "of each selected deposit, even if the DOI is already deposited."
    )

    def is_applicable(self, deposit):
        return bool(deposit.article_id)

    @classmethod
    def execute_action(cls, objects, self=None, **kwargs):
        # Evita importação circular
        from doi_manager.tasks import task_deposit_article

        user_id = self.request.user.pk
        articles = {}
        for deposit in objects:
            articles.setdefault(deposit.article_id, deposit.crossref_configuration_id)

        def dispatch():
            for article_id, crossref_configuration_id in articles.items():
                task_deposit_article.apply_async(
                    kwargs=dict(
                        article_id=article_id,
                        crossref_configuration_id=crossref_configuration_id,
                        user_id=user_id,
                        trigger=choices.DEPOSIT_TRIGGER_MANUAL,
                        skip_deposited=False,
                    )
                )

        transaction.on_commit(dispatch)
        return len(articles), 0

    def get_success_message(self, num_parent_objects, num_child_objects):
        return ngettext(
            "DOI deposit requested for %(n)d article",
            "DOI deposit requested for %(n)d articles",
            num_parent_objects,
        ) % {"n": num_parent_objects}


class CheckStatusBulkAction(DOIDepositBulkAction):
    display_name = _("Check status")
    action_type = "doi_check_status"
    aria_label = _("Check the Crossref result of the selected deposits")
    action_priority = 20
    confirmation_message = _(
        "The result of each selected deposit will be requested to Crossref. "
        "Only submitted deposits have a result to check."
    )

    def is_applicable(self, deposit):
        return deposit.status == choices.DEPOSIT_STATUS_SUBMITTED

    @classmethod
    def execute_action(cls, objects, self=None, **kwargs):
        # Evita importação circular
        from doi_manager.tasks import task_check_deposit_status

        user_id = self.request.user.pk
        deposit_ids = [deposit.pk for deposit in objects]

        def dispatch():
            for deposit_id in deposit_ids:
                task_check_deposit_status.apply_async(
                    kwargs=dict(deposit_id=deposit_id, user_id=user_id, retry=False)
                )

        transaction.on_commit(dispatch)
        return len(deposit_ids), 0

    def get_success_message(self, num_parent_objects, num_child_objects):
        return ngettext(
            "Result requested to Crossref for %(n)d deposit",
            "Result requested to Crossref for %(n)d deposits",
            num_parent_objects,
        ) % {"n": num_parent_objects}
