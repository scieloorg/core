from django.contrib.auth import get_user_model
from wagtail.permission_policies import ModelPermissionPolicy
from wagtail.snippets.views.snippets import CreateView, EditView, SnippetViewSet


class CommonControlFieldCreateView(CreateView):
    """
    Grava creator antes do save_instance padrão do Wagtail, que mantém o
    registro no histórico, a mensagem de sucesso e os hooks.
    """

    def save_instance(self):
        self.form.instance.creator = self.request.user
        return super().save_instance()


class CommonControlFieldEditView(EditView):
    """Como CommonControlFieldCreateView, mas grava updated_by."""

    def save_instance(self):
        self.form.instance.updated_by = self.request.user
        return super().save_instance()


class CommonControlFieldViewSet(SnippetViewSet):
    """ViewSet base para modelos CommonControlField."""

    add_view_class = CommonControlFieldCreateView
    edit_view_class = CommonControlFieldEditView


class DeniedActionsPermissionPolicy(ModelPermissionPolicy):
    """
    Permission policy que nega ``denied_actions`` para todos os usuários
    (inclusive superusuários); demais ações seguem ModelPermissionPolicy.
    """

    denied_actions = ()

    def user_has_permission(self, user, action):
        if action in self.denied_actions:
            return False
        return super().user_has_permission(user, action)

    def user_has_any_permission(self, user, actions):
        return any(self.user_has_permission(user, action) for action in actions)

    def users_with_any_permission(self, actions):
        actions = [action for action in actions if action not in self.denied_actions]
        if not actions:
            return get_user_model().objects.none()
        return super().users_with_any_permission(actions)


class NoAddPermissionPolicy(DeniedActionsPermissionPolicy):
    """Registros criados somente pelo sistema."""

    denied_actions = ("add",)


class ReadOnlyPermissionPolicy(DeniedActionsPermissionPolicy):
    """Registros que só podem ser consultados, como os de auditoria."""

    denied_actions = ("add", "change", "delete")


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
