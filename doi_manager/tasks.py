"""
Tarefas do depósito de DOI (ver doi_manager.deposit).

- task_auto_deposit: depósito automático dos prefixos com auto_deposit
  ligado (agendado em bigbang.tasks_scheduler); disparado manualmente para
  um prefixo, ignora auto_deposit
- task_deposit_article: triagem, XML e envio do depósito de um artigo
- task_submit_deposit / task_check_deposit_status: envio e resultado, com
  novas tentativas em falhas de comunicação
- task_check_pending_deposits: consulta os depósitos enviados sem resultado
"""
import logging

from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils import timezone

from config import celery_app
from doi_manager import choices
from doi_manager.exceptions import CrossrefRequestError

LOGGER = logging.getLogger(__name__)
User = get_user_model()


def get_setting(name, default):
    return getattr(settings, name, default)


def get_user(user_id=None, username=None):
    if user_id:
        return User.objects.filter(pk=user_id).first()
    if username:
        return User.objects.filter(username=username).first()


@celery_app.task(bind=True)
def task_auto_deposit(
    self,
    username=None,
    user_id=None,
    crossref_configuration_ids=None,
    from_date=None,
    until_date=None,
):
    """
    Seleciona os artigos dos periódicos de cada prefixo (pelo histórico de
    prefixos) atualizados desde o último depósito automático e dispara o
    depósito de cada um. Artigos já depositados com sucesso são ignorados.
    """
    # Evita importação circular
    from doi_manager.deposit import get_articles_to_deposit, get_auto_deposit_from_date
    from doi_manager.models import CrossRefConfiguration

    user = get_user(user_id, username)
    if crossref_configuration_ids:
        # disparo manual: não depende de auto_deposit
        queryset = CrossRefConfiguration.objects.filter(pk__in=crossref_configuration_ids)
    else:
        queryset = CrossRefConfiguration.objects.filter(auto_deposit=True)

    total = 0
    for crossref_configuration in queryset:
        started_at = timezone.now()
        articles = get_articles_to_deposit(
            crossref_configuration,
            from_date or get_auto_deposit_from_date(crossref_configuration, started_at),
            until_date,
        )
        for article_id in articles.values_list("pk", flat=True):
            task_deposit_article.apply_async(
                kwargs=dict(
                    article_id=article_id,
                    crossref_configuration_id=crossref_configuration.pk,
                    user_id=user.pk if user else None,
                    trigger=choices.DEPOSIT_TRIGGER_AUTOMATIC,
                    skip_deposited=True,
                )
            )
            total += 1
        if not from_date and not until_date:
            crossref_configuration.last_auto_deposit_at = started_at
            crossref_configuration.save(update_fields=["last_auto_deposit_at"])
    LOGGER.info("DOI deposit dispatched for %s articles", total)
    return total


@celery_app.task(bind=True)
def task_deposit_article(
    self,
    article_id,
    crossref_configuration_id=None,
    user_id=None,
    username=None,
    trigger=choices.DEPOSIT_TRIGGER_MANUAL,
    skip_deposited=False,
    account_id=None,
):
    # Evita importação circular
    from article.models import Article
    from doi_manager.deposit import create_article_deposit
    from doi_manager.models import CrossrefAccount, CrossRefConfiguration

    user = get_user(user_id, username)
    deposit = create_article_deposit(
        Article.objects.get(pk=article_id),
        user=user,
        crossref_configuration=(
            CrossRefConfiguration.objects.get(pk=crossref_configuration_id)
            if crossref_configuration_id
            else None
        ),
        trigger=trigger,
        skip_deposited=skip_deposited,
        account=CrossrefAccount.objects.filter(pk=account_id).first() if account_id else None,
    )
    if deposit and deposit.status == choices.DEPOSIT_STATUS_PREPARED:
        task_submit_deposit.apply_async(
            kwargs=dict(deposit_id=deposit.pk, user_id=user.pk if user else None)
        )
    return deposit.pk if deposit else None


@celery_app.task(
    bind=True,
    max_retries=get_setting("DOI_MANAGER_SUBMIT_MAX_RETRIES", 20),
    default_retry_delay=get_setting("DOI_MANAGER_RETRY_DELAY", 600),
)
def task_submit_deposit(self, deposit_id, user_id=None, username=None):
    # Evita importação circular
    from doi_manager.deposit import submit_deposit
    from doi_manager.models import DOIDeposit

    deposit = DOIDeposit.objects.get(pk=deposit_id)
    try:
        submitted = submit_deposit(deposit, get_user(user_id, username))
    except CrossrefRequestError as e:
        raise self.retry(exc=e)
    if submitted:
        task_check_deposit_status.apply_async(
            kwargs=dict(deposit_id=deposit.pk, user_id=user_id),
            countdown=get_setting("DOI_MANAGER_RETRY_DELAY", 600),
        )
    return submitted


@celery_app.task(
    bind=True,
    max_retries=get_setting("DOI_MANAGER_STATUS_MAX_RETRIES", 144),
    default_retry_delay=get_setting("DOI_MANAGER_RETRY_DELAY", 600),
)
def task_check_deposit_status(self, deposit_id, user_id=None, username=None, retry=True):
    """
    Consulta o resultado; enquanto a Crossref não conclui, tenta de novo.
    Esgotadas as tentativas, o depósito continua enviado e é consultado por
    task_check_pending_deposits
    """
    # Evita importação circular
    from doi_manager.deposit import check_deposit_status
    from doi_manager.models import DOIDeposit

    deposit = DOIDeposit.objects.get(pk=deposit_id)
    try:
        completed = check_deposit_status(deposit, get_user(user_id, username))
    except CrossrefRequestError as e:
        if not retry:
            return False
        raise self.retry(exc=e)
    if not completed and retry:
        raise self.retry()
    return completed


@celery_app.task(bind=True)
def task_check_pending_deposits(self, username=None, user_id=None):
    # Evita importação circular
    from doi_manager.models import DOIDeposit

    total = 0
    for deposit_id in DOIDeposit.objects.filter(
        status=choices.DEPOSIT_STATUS_SUBMITTED
    ).values_list("pk", flat=True):
        task_check_deposit_status.apply_async(
            kwargs=dict(deposit_id=deposit_id, user_id=user_id, username=username, retry=False)
        )
        total += 1
    return total
