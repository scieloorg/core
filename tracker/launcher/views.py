import logging
from urllib.parse import urlencode

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponseRedirect
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django.views.generic import TemplateView
from django.views.generic.edit import FormView
from wagtail.admin.views.generic.base import WagtailAdminTemplateMixin

from tracker.launcher.registry import get_task, get_tasks
from tracker.models import TaskTracker


class SuperuserOnlyViewMixin:
    def dispatch(self, request, *args, **kwargs):
        if not (request.user.is_active and request.user.is_superuser):
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)


def task_tracker_list_url(name):
    return reverse("wagtailsnippets_tracker_tasktracker:list") + "?" + urlencode(
        {"name": name}
    )


class TaskIndexView(SuperuserOnlyViewMixin, WagtailAdminTemplateMixin, TemplateView):
    """
    Lista as tasks registradas (ver ``tracker.launcher.registry``), com as
    filhas que cada uma agenda e as últimas execuções no ``TaskTracker``.
    """

    template_name = "tracker/launcher/index.html"
    page_title = _("Run tasks")
    header_icon = "tasks"
    recent_runs = 3

    def get_breadcrumbs_items(self):
        return self.breadcrumbs_items + [{"url": "", "label": self.page_title}]

    def get_context_data(self, **kwargs):
        groups = {}
        for launchable_task in get_tasks():
            runs = []
            if launchable_task.tracker_names:
                runs = list(
                    TaskTracker.objects.filter(name__in=launchable_task.tracker_names)
                    .order_by("-created")[: self.recent_runs]
                )
            groups.setdefault(launchable_task.group, []).append(
                {
                    "task": launchable_task,
                    "run_url": reverse(
                        "task_launcher:run", args=[launchable_task.key]
                    ),
                    "runs": runs,
                    "tracker_urls": [
                        (name.rsplit(".", 1)[-1], task_tracker_list_url(name))
                        for name in launchable_task.tracker_names
                    ],
                }
            )
        context = super().get_context_data(**kwargs)
        context["groups"] = list(groups.items())
        return context


class RunTaskView(SuperuserOnlyViewMixin, WagtailAdminTemplateMixin, FormView):
    """Formulário de uma task; ao enviar, agenda a task no Celery."""

    template_name = "tracker/launcher/run.html"
    header_icon = "tasks"

    def dispatch(self, request, *args, **kwargs):
        self.launchable_task = get_task(kwargs["key"])
        if self.launchable_task is None:
            raise Http404
        return super().dispatch(request, *args, **kwargs)

    @property
    def page_title(self):
        return self.launchable_task.label

    @property
    def index_url(self):
        return reverse("task_launcher:index")

    def get_form(self, form_class=None):
        return self.launchable_task.build_form(**self.get_form_kwargs())

    def get_breadcrumbs_items(self):
        return self.breadcrumbs_items + [
            {"url": self.index_url, "label": _("Run tasks")},
            {"url": "", "label": self.page_title},
        ]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(
            launchable_task=self.launchable_task,
            action_url=self.request.path,
            index_url=self.index_url,
            submit_button_label=_("Run"),
            submit_button_active_label=_("Scheduling…"),
            media=context["form"].media,
        )
        return context

    def form_valid(self, form):
        kwargs = form.task_kwargs()
        self.launchable_task.task.delay(
            user_id=self.request.user.id,
            username=self.request.user.username,
            **kwargs,
        )
        logging.info(
            "%s scheduled by %s: %s",
            self.launchable_task.task_path,
            self.request.user.username,
            kwargs,
        )
        messages.success(
            self.request,
            _("“%(task)s” was scheduled. Follow its progress in the Event Tracker.")
            % {"task": self.launchable_task.label},
        )
        return HttpResponseRedirect(self.index_url)
