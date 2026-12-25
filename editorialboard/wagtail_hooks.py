from django.http import HttpResponseRedirect
from django.utils.translation import gettext_lazy as _
from wagtail.admin.panels import FieldPanel, InlinePanel
from wagtail.snippets.models import register_snippet
from wagtail.snippets.views.snippets import CreateView, SnippetViewSet, SnippetViewSetGroup
from wagtailautocomplete.edit_handlers import AutocompletePanel

from collection.filters import CollectionFilterViewSetMixin
from config.menu import get_menu_order

from .models import EditorialBoardHTML, EditorialBoardMember, RoleModel


class EditorialBoardMemberCreateView(CreateView):
    def form_valid(self, form):
        self.object = form.save_all(self.request.user)
        return HttpResponseRedirect(self.get_success_url())


class EditorialBoardMemberAdmin(SnippetViewSet):
    model = EditorialBoardMember
    add_view_class = EditorialBoardMemberCreateView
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
    panels = [
        AutocompletePanel("journal"),
        AutocompletePanel("researcher"),
        InlinePanel("role_editorial_board", label=_("Role")),
    ]


class RoleModelAdmin(SnippetViewSet):
    model = RoleModel
    menu_label = _("Editorial Board Roles")
    menu_icon = "folder"
    menu_order = 9
    add_to_settings_menu = False
    list_display = ("declared_role", "std_role", "updated", "created")
    list_filter = ("std_role",)
    search_fields = ("declared_role",)


class EditorialBoardHTMLAdmin(CollectionFilterViewSetMixin, SnippetViewSet):
    model = EditorialBoardHTML
    menu_label = _("Editorial Board HTML")
    menu_icon = "code"
    menu_order = 300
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
