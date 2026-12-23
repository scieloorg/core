from django.utils.translation import gettext_lazy as _

ERROR = "ERROR"
EXCEPTION = "EXCEPTION"
INFO = "INFO"
WARNING = "WARNING"

EVENT_MSG_TYPE = [
    (ERROR, _("error")),
    (WARNING, _("warning")),
    (INFO, _("info")),
    (EXCEPTION, _("exception")),
]


PROGRESS_STATUS_IGNORED = "IGNORED"
PROGRESS_STATUS_REPROC = "REPROC"
PROGRESS_STATUS_TODO = "TODO"
PROGRESS_STATUS_DOING = "DOING"
PROGRESS_STATUS_DONE = "DONE"
PROGRESS_STATUS_PENDING = "PENDING"

PROGRESS_STATUS = (
    (PROGRESS_STATUS_REPROC, _("To reprocess")),
    (PROGRESS_STATUS_TODO, _("To do")),
    (PROGRESS_STATUS_DONE, _("Done")),
    (PROGRESS_STATUS_DOING, _("Doing")),
    (PROGRESS_STATUS_PENDING, _("Pending")),
    (PROGRESS_STATUS_IGNORED, _("ignored")),
)



# execução de uma task (TaskTracker)
TASK_TRACK_STATUS_STARTED = "started"
TASK_TRACK_STATUS_INTERRUPTED = "interrupted"
TASK_TRACK_STATUS_FINISHED = "finished"
# parou de forma controlada (orçamento de tempo) e segue em outra execução
TASK_TRACK_STATUS_CONTINUED = "continued"

TASK_TRACK_STATUS = (
    (TASK_TRACK_STATUS_STARTED, _("started")),
    (TASK_TRACK_STATUS_INTERRUPTED, _("interrupted")),
    (TASK_TRACK_STATUS_FINISHED, _("finished")),
    (TASK_TRACK_STATUS_CONTINUED, _("continued in another execution")),
)
