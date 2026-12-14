"""
Tasks de ``article.tasks`` que podem ser disparadas pela interface web do
admin (ver ``tracker.launcher``).

O teste ``article/tests/test_task_launcher.py`` compara o registro com a
assinatura real de cada task, para que uma mudança na task não passe
despercebida.
"""

from django.utils.translation import gettext_lazy as _

from tracker.launcher import Field, LaunchableTask, Section, register
from tracker.launcher.fields import BOOL, DATE, INT, LIST, MULTIPLE_CHOICE, TEXT


def collection_choices():
    from collection.models import Collection

    return [
        (acron3, f"{acron3} - {name or ''}")
        for acron3, name in Collection.objects.order_by("acron3").values_list(
            "acron3", "main_name"
        )
        if acron3
    ]


FIELDS = {
    # escopo
    "collection_acron_list": Field(
        MULTIPLE_CHOICE,
        _("Collections"),
        _("None selected = all collections"),
        choices=collection_choices,
    ),
    "journal_acron_list": Field(
        LIST, _("Journal acronyms"), _("Comma separated. Empty = all journals")
    ),
    "from_date": Field(
        DATE, _("Updated from"), _("Empty = since the beginning of the source")
    ),
    "until_date": Field(DATE, _("Updated until"), _("Empty = today")),
    # coleta
    "opac_url": Field(
        TEXT,
        _("OPAC URL"),
        _(
            "Harvest from this OPAC instead of ArticleMeta. "
            "Empty = OPAC only for the scl collection"
        ),
    ),
    "limit": Field(INT, _("Documents per page"), _("Empty = default value")),
    "stop": Field(
        INT, _("Last page (OPAC)"), _("Stop after this page. Empty = all pages")
    ),
    "timeout": Field(INT, _("Timeout (seconds)"), _("HTTP timeout of each request")),
    # processamento
    "force_update": Field(
        BOOL, _("Force update"), _("Also reprocess documents already loaded")
    ),
    "auto_solve_pid_conflict": Field(BOOL, _("Automatically solve PID conflicts")),
    "export_to_articlemeta": Field(BOOL, _("Export to ArticleMeta")),
}

GROUP_ARTICLES = _("Articles")

ARTICLE_TASKS = (
    LaunchableTask(
        key="harvest_articles",
        fields=FIELDS,
        task_path="article.tasks.task_harvest_articles",
        group=GROUP_ARTICLES,
        label=_("Harvest articles"),
        description=_(
            "Harvests the documents from OPAC or ArticleMeta and schedules "
            "the processing of each one, up to the export to ArticleMeta."
        ),
        children=("task_process_article_pipeline",),
        sections=(
            Section(
                _("Scope"),
                ("collection_acron_list", "journal_acron_list", "from_date", "until_date"),
            ),
            Section(_("Harvest"), ("opac_url", "limit", "stop", "timeout")),
            Section(
                _("Processing options"),
                ("force_update", "auto_solve_pid_conflict", "export_to_articlemeta"),
            ),
        ),
        tracker_names=("article.tasks.task_harvest_articles",),
    ),
)

register(*ARTICLE_TASKS)
