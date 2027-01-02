import logging

from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods
from kombu.exceptions import OperationalError
from wagtail.admin import messages

from tracker.execution.recovery import NotResumableError, resume_execution
from tracker.models import TaskTracker

LIST_URL_NAME = "wagtailsnippets_tracker_tasktracker:list"


@require_http_methods(["GET", "POST"])
def resume_task(request, pk):
    """Pede confirmação (GET) e retoma a execução de onde parou (POST)."""
    if not request.user.has_perm("tracker.change_tasktracker"):
        raise PermissionDenied
    execution = get_object_or_404(TaskTracker, pk=pk)
    if request.method == "GET":
        return render(
            request,
            "tracker/resume_task.html",
            {"execution": execution, "list_url_name": LIST_URL_NAME},
        )
    try:
        resume_execution(execution)
    except NotResumableError:
        messages.warning(
            request,
            _(
                "This execution can't be resumed: it has finished, is still "
                "running or has already been resumed."
            ),
        )
    except OperationalError as e:
        logging.warning(f"Unable to resume execution {pk}: {e}")
        messages.error(
            request,
            _(
                "We couldn't resume this execution because the task queue is "
                "unavailable. Nothing was lost: please try again in a few minutes."
            ),
        )
    else:
        messages.success(
            request,
            _(
                "All set! The execution will continue from where it stopped. "
                "You can follow it in this list."
            ),
        )
    return redirect(LIST_URL_NAME)
