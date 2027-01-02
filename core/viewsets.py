from django.contrib.auth import get_user_model
from wagtail.permission_policies import ModelPermissionPolicy
from wagtail.snippets.views.snippets import CreateView, EditView, SnippetViewSet

from collection.filters import CollectionFilterViewSetMixin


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


class ClassicWebsitePageHTMLViewSet(CollectionFilterViewSetMixin, SnippetViewSet):
    """ViewSet base para as páginas coletadas do site clássico (journal.ClassicWebsitePageHTML)."""

    menu_icon = "code"
    add_to_settings_menu = False
    list_display = (
        "scielo_journal",
        "language",
        "status",
        "http_status",
        "fetched_at",
    )
    list_filter = ("status", "language", "scielo_journal__collection")
    search_fields = (
        "id",
        "scielo_journal__journal__title",
        "scielo_journal__journal_acron",
    )
