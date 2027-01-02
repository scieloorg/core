from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from wagtail.permissions import policy_registry, register_permission_policy
from wagtail.snippets.models import register_snippet
from wagtail.snippets.views.snippets import (
    DeleteView,
    SnippetViewSet,
    SnippetViewSetGroup,
)
from wagtailautocomplete.edit_handlers import AutocompletePanel

from config.menu import get_menu_order
from core.viewsets import (
    ClassicWebsitePageHTMLViewSet,
    CommonControlFieldCreateView,
    CommonControlFieldEditView,
    UserScopedViewSetMixin,
)
from journal.permissions import JournalPermissionPolicy

from .models import EditorialBoardHTML, EditorialBoardMember, RoleModel
from .proxys import JournalProxyEditorialBoard

register_permission_policy(
    EditorialBoardMember, JournalPermissionPolicy(EditorialBoardMember, "journal")
)


class BackToJournalMixin:
    """Volta para a aba dos membros no formulário do periódico."""

    def get_success_url(self):
        policy = policy_registry.get_by_type(JournalProxyEditorialBoard)
        if self.object.journal_id and policy.user_has_permission(
            self.request.user, "change"
        ):
            url_name = JournalProxyEditorialBoard.snippet_viewset.get_url_name("edit")
            return reverse(url_name, args=[self.object.journal_id]) + "#tab-members"
        return super().get_success_url()


class SetResearcherMixin(BackToJournalMixin):
    """Cria o pesquisador a partir dos campos manuais antes de gravar."""

    def form_valid(self, form):
        try:
            form.set_researcher(self.request.user)
        except ValidationError as e:
            form.add_error(None, e)
            return self.form_invalid(form)
        return super().form_valid(form)


class EditorialBoardMemberCreateView(SetResearcherMixin, CommonControlFieldCreateView):
    def get_initial(self):
        return {**super().get_initial(), "journal": self.request.GET.get("journal")}


class EditorialBoardMemberEditView(SetResearcherMixin, CommonControlFieldEditView):
    pass


class EditorialBoardMemberDeleteView(BackToJournalMixin, DeleteView):
    pass


class EditorialBoardMemberAdmin(UserScopedViewSetMixin, SnippetViewSet):
    model = EditorialBoardMember
    add_view_class = EditorialBoardMemberCreateView
    edit_view_class = EditorialBoardMemberEditView
    delete_view_class = EditorialBoardMemberDeleteView
    menu_label = _("Editorial Board Member")
    menu_icon = "folder"
    menu_order = 200
    add_to_settings_menu = False
    list_display = (
        "journal",
        "researcher",
    )
    search_fields = (
        "journal__title",
        "researcher__fullname",
    )
    panels = [AutocompletePanel("journal"), *EditorialBoardMember.panels]


class RoleModelAdmin(SnippetViewSet):
    model = RoleModel
    menu_label = _("Editorial Board Roles")
    menu_icon = "folder"
    menu_order = 9
    add_to_settings_menu = False
    list_display = ("declared_role", "std_role", "updated", "created")
    list_filter = ("std_role",)
    search_fields = ("declared_role",)


class EditorialBoardHTMLAdmin(ClassicWebsitePageHTMLViewSet):
    model = EditorialBoardHTML
    menu_label = _("Editorial Board HTML")
    menu_order = 300
    list_filter = (
        *ClassicWebsitePageHTMLViewSet.list_filter,
        "scielo_journal__show_structured_editorial_board",
    )


class EditorialBoardMemberGroupViewSet(SnippetViewSetGroup):
    menu_label = _("Editorial Board")
    menu_icon = "folder-open-inverse"
    menu_order = get_menu_order("editorialboard")
    add_to_admin_menu = True
    items = (
        EditorialBoardMemberAdmin,
        RoleModelAdmin,
        EditorialBoardHTMLAdmin,
    )


register_snippet(EditorialBoardMemberGroupViewSet)
