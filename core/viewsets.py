from django.contrib.auth import get_user_model
from django.http import HttpResponseRedirect
from wagtail.permission_policies import ModelPermissionPolicy
from wagtail.snippets.views.snippets import SnippetViewSet


class CommonControlFieldViewSet(SnippetViewSet):
    """ViewSet base com save_instance compartilhado"""
    
    def save_instance(self, instance, form, is_new):
        if hasattr(form, 'save_all'):
            return form.save_all(self.request.user)
        return super().save_instance(instance, form, is_new)

class NoAddPermissionPolicy(ModelPermissionPolicy):
    """
    Permission policy que nega a ação "add" para todos os usuários
    (inclusive superusuários); demais ações seguem ModelPermissionPolicy.
    """

    def user_has_permission(self, user, action):
        if action == "add":
            return False
        return super().user_has_permission(user, action)

    def user_has_any_permission(self, user, actions):
        return any(self.user_has_permission(user, action) for action in actions)

    def users_with_any_permission(self, actions):
        actions = [action for action in actions if action != "add"]
        if not actions:
            return get_user_model().objects.none()
        return super().users_with_any_permission(actions)


class LegacyRecordSnippetViewSet(CommonControlFieldViewSet):
    """
    ViewSet base para registros legados (AMJournal, AMIssue, AMArticle):
    são criados somente pelo sistema (importação do ArticleMeta ou geração
    automática do pid), por isso a criação pelo admin fica desabilitada
    (sem botão "Adicionar" e acesso negado em .../add/).
    """

    @property
    def permission_policy(self):
        return NoAddPermissionPolicy(self.model)
