from django.urls import include, path, reverse
from django.utils.translation import gettext_lazy as _
from wagtail import hooks
from wagtail.admin.menu import Menu, MenuItem, SubmenuMenuItem
from wagtail.snippets.models import register_snippet
from wagtail.snippets.views.snippets import SnippetViewSet, SnippetViewSetGroup

from config.menu import get_menu_order

from .models import Hello, TaskTracker, UnexpectedEvent


class UnexpectedEventModelAdmin(SnippetViewSet):
    model = UnexpectedEvent
    inspect_view_enabled = True
    menu_label = _("Unexpected Events")
    menu_icon = "folder"
    menu_order = 200
    add_to_settings_menu = False
    list_per_page = 10

    list_display = (
        "item",
        "action",
        "exception_type",
        "exception_msg",
        "created",
        "updated"
    )
    list_filter = ("action", "exception_type", )
    search_fields = (
        "exception_msg",
        "detail",
        "action",
        "item",
    )
    inspect_view_fields = (
        "action",
        "item",
        "exception_type",
        "exception_msg",
        "traceback",
        "detail",
        "created",
    )


class HelloModelAdmin(SnippetViewSet):
    model = Hello
    inspect_view_enabled = True
    menu_label = _("Hello events")
    menu_icon = "folder"
    menu_order = 200
    add_to_settings_menu = False
    list_per_page = 10

    list_display = (
        "status",
        "exception_type",
        "exception_msg",
        "traceback",
        "created",
    )
    list_filter = ("status", "exception_type",)
    search_fields = (
        "exception_msg",
        "detail",
    )
    inspect_view_fields = (
        "exception_type",
        "exception_msg",
        "traceback",
        "detail",
        "created",
    )


class TaskTrackerModelAdmin(SnippetViewSet):
    model = TaskTracker
    inspect_view_enabled = True
    menu_label = _("Event Tracker")
    menu_icon = "tasks"
    menu_order = 200
    add_to_settings_menu = False
    list_per_page = 20

    list_display = (
        "name",
        "item",
        "total_to_process",
        "total_processed",
        "status",
        "continuation_number",
        "created",
        "updated",
    )
    list_filter = ("status", "name")
    search_fields = ("name", "item", "task_id")
    inspect_view_fields = (
        "name",
        "item",
        "status",
        "created",
        "updated",
        "task_id",
        "continuation_number",
        "parent",
        "progress",
        "detail",
    )


class UnexpectedEventModelAdminGroup(SnippetViewSetGroup):
    menu_icon = "folder"
    menu_label = _("Unexpected errors")
    menu_order = get_menu_order("tracker")
    items = (UnexpectedEventModelAdmin, TaskTrackerModelAdmin, HelloModelAdmin)


register_snippet(UnexpectedEventModelAdminGroup)


# submenu do admin que recebe "Executar tarefas" (ver tracker.launcher):
# o grupo "Tasks" de django_celery_beat
RUN_TASKS_PARENT_MENU = "scheduled-tasks"


@hooks.register("register_admin_urls")
def register_task_launcher_urls():
    return [
        path(
            "tracker/tasks/",
            include("tracker.launcher.urls", namespace="task_launcher"),
        ),
    ]


@hooks.register("construct_main_menu")
def add_run_tasks_to_tasks_menu(request, menu_items):
    """
    Acrescenta "Executar tarefas" (ver tracker.launcher) ao submenu
    ``RUN_TASKS_PARENT_MENU``, só para superusuários. O submenu é
    substituído por uma cópia para não alterar o menu compartilhado entre
    as requisições.
    """
    if not request.user.is_superuser:
        return
    for index, item in enumerate(menu_items):
        if item.name == RUN_TASKS_PARENT_MENU and isinstance(item, SubmenuMenuItem):
            run_tasks = MenuItem(
                _("Run tasks"),
                reverse("task_launcher:index"),
                name="run-tasks",
                icon_name="tasks",
                order=0,
            )
            submenu_items = [run_tasks] + list(
                item.menu.menu_items_for_request(request)
            )
            menu_items[index] = SubmenuMenuItem(
                item.label,
                Menu(items=submenu_items),
                name=item.name,
                icon_name=item.icon_name,
                classname=item.classname,
                order=item.order,
                attrs=item.attrs,
            )
            return
