from django.core.exceptions import PermissionDenied
from wagtail.snippets.views.snippets import (
    CreateView,
    DeleteView,
    EditView,
    InspectView,
    SnippetViewSet,
)

from doi_manager.permissions import filter_by_user


class CommonControlFieldSaveMixin:
    """
    Grava creator (criação) ou updated_by (edição) com o usuário da
    requisição
    """

    def save_instance(self):
        if self.form.instance.pk:
            self.form.instance.updated_by = self.request.user
        else:
            self.form.instance.creator = self.request.user
        return super().save_instance()


class UserScopedCreateView(CommonControlFieldSaveMixin, CreateView):
    pass


class CommonControlFieldEditView(CommonControlFieldSaveMixin, EditView):
    pass


class CommonControlFieldSnippetViewSet(SnippetViewSet):
    """
    ViewSet sem restrição por periódico (por exemplo, a tabela de taxas),
    que grava creator e updated_by
    """

    add_view_class = UserScopedCreateView
    edit_view_class = CommonControlFieldEditView


class UserScopedObjectMixin:
    """
    Nega acesso a objetos fora do escopo do usuário (ver
    doi_manager.permissions.filter_by_user)
    """

    journal_lookup = None
    user_lookup = None

    def get_object(self, queryset=None):
        obj = super().get_object(queryset)
        allowed = filter_by_user(
            type(obj).objects.filter(pk=obj.pk),
            self.request.user,
            self.journal_lookup,
            self.user_lookup,
        )
        if not allowed.exists():
            raise PermissionDenied
        return obj


class UserScopedEditView(UserScopedObjectMixin, CommonControlFieldSaveMixin, EditView):
    pass


class UserScopedDeleteView(UserScopedObjectMixin, DeleteView):
    pass


class UserScopedInspectView(UserScopedObjectMixin, InspectView):
    pass


class UserScopedViewSet(SnippetViewSet):
    """
    ViewSet cujos registros são restritos aos periódicos do usuário
    (journal_lookup: caminho do modelo até o periódico; user_lookup: caminho
    até o usuário vinculado, opcional)
    """

    journal_lookup = None
    user_lookup = None
    add_view_class = UserScopedCreateView
    edit_view_class = UserScopedEditView
    delete_view_class = UserScopedDeleteView
    inspect_view_class = UserScopedInspectView

    def get_queryset(self, request):
        return filter_by_user(
            self.model.objects.all(), request.user, self.journal_lookup, self.user_lookup
        )

    def get_scope_kwargs(self):
        return {"journal_lookup": self.journal_lookup, "user_lookup": self.user_lookup}

    def get_edit_view_kwargs(self, **kwargs):
        return super().get_edit_view_kwargs(**self.get_scope_kwargs(), **kwargs)

    def get_delete_view_kwargs(self, **kwargs):
        return super().get_delete_view_kwargs(**self.get_scope_kwargs(), **kwargs)

    def get_inspect_view_kwargs(self, **kwargs):
        return super().get_inspect_view_kwargs(**self.get_scope_kwargs(), **kwargs)
