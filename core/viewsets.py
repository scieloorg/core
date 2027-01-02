from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from wagtail.permission_policies import ModelPermissionPolicy
from wagtail.permissions import policy_registry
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


class UserScopedViewMixin:
    """
    O Wagtail só confere a permissão do modelo ao abrir um registro pela URL;
    aqui a política do modelo é conferida também para o registro.
    """

    def get_object(self, *args, **kwargs):
        instance = super().get_object(*args, **kwargs)
        if instance is None:  # view de criação
            return None
        policy = policy_registry.get_by_type(self.model)
        if not policy.user_has_any_permission_for_instance(
            self.request.user, ["change", "delete", "view"], instance
        ):
            raise PermissionDenied
        return instance


class UserScopedViewSetMixin:
    """
    Aplica a UserScopedPermissionPolicy registrada para o modelo à listagem e
    a todas as views que abrem um registro (edição, exclusão, histórico...).
    """

    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        if queryset is None:
            queryset = self.model._default_manager.all()
        return policy_registry.get_by_type(self.model).filter_queryset(
            queryset, request.user
        )

    def construct_view(self, view_class, **kwargs):
        if hasattr(view_class, "get_object"):
            view_class = type(
                view_class.__name__, (UserScopedViewMixin, view_class), {}
            )
        return super().construct_view(view_class, **kwargs)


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
