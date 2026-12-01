from django.contrib.auth import get_user_model
from django.utils.translation import gettext_lazy as _

from article.models import AMArticle
from collection.models import Collection
from config import celery_app
from issue.models import AMIssue
from journal.models import AMJournal

User = get_user_model()


def _get_user(user_id=None, username=None):
    if user_id:
        return User.objects.get(pk=user_id)
    if username:
        return User.objects.get(username=username)
    raise ValueError("user_id or username is required")


@celery_app.task(bind=True)
def task_load_collections(self, user_id=None, username=None):
    user = _get_user(user_id, username)
    Collection.load(user)


@celery_app.task(bind=True)
def task_complete_network_classification(self, user_id=None, username=None):
    """
    Preenche network_classification das coleções que estão sem esse dado
    """
    user = _get_user(user_id, username)
    return Collection.complete_network_classification(user)


@celery_app.task(bind=True)
def task_complete_am_flags(self, user_id=None, username=None, collection_acron_list=None):
    """
    Preenche allow_import_from_am e allow_export_to_am dos registros
    AMJournal, AMIssue e AMArticle conforme o platform_status da coleção
    (ver BaseLegacyRecord.complete_am_flags):

    - platform_status="new": allow_import_from_am=False, allow_export_to_am=True
    - demais: allow_import_from_am=True, allow_export_to_am=False, exceto
      registros mantidos no core (allow_import_from_am=False)

    Args:
        collection_acron_list: restringe às coleções informadas (opcional)
    """
    user = _get_user(user_id, username)
    return {
        model.__name__: model.complete_am_flags(user, collection_acron_list)
        for model in (AMJournal, AMIssue, AMArticle)
    }
