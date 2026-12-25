from django.utils.translation import gettext_lazy as _
from wagtail.admin.panels import TabbedInterface

from editorialboard.display import EditorialBoardDisplayForm
from editorialboard.panels import MembersTab
from journal.display import ClassicWebsiteTab, DisplayTab
from journal.models import Journal


class JournalProxyEditorialBoard(Journal):
    """Corpo editorial do periódico: dados que mudam com frequência."""

    base_form_class = EditorialBoardDisplayForm
    edit_handler = TabbedInterface(
        [
            DisplayTab(heading=_("Display on the website")),
            MembersTab(heading=_("Member records")),
            ClassicWebsiteTab(heading=_("Classic website page")),
        ]
    )

    class Meta:
        proxy = True
        verbose_name = _("Editorial Board")
        verbose_name_plural = _("Editorial Board")
