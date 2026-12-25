from django.utils.translation import gettext_lazy as _

from editorialboard.choices import ROLE
from editorialboard.models import EditorialBoardHTML, EditorialBoardMember
from journal.display import WebsiteSection, WebsiteSectionForm


class EditorialBoardSection(WebsiteSection):
    choice_field = "show_structured_editorial_board"
    html_model = EditorialBoardHTML
    html_name = "edboard_html"
    template_name = "journalpage/includes/about/editorial_board.html"
    extra_context = {"role_editorial_board": ROLE}
    records_label = _("Member records")
    records_tab = "members"
    complete_label = _("Complete the member records")
    no_records_error = _(
        "Register at least one member with a role before showing the member records."
    )

    def get_records(self, journal, language_code):
        return {
            "editorial_board": EditorialBoardMember.get_editorial_board_with_role(
                journal
            )
        }

    def has_records(self, journal):
        return self.get_members(journal).complete().exists()

    def get_summary(self, journal):
        members = self.get_members(journal)
        return _(
            "Members: %(total)s. Without a role, not shown on the website: %(incomplete)s."
        ) % {"total": members.count(), "incomplete": members.incomplete().count()}

    @staticmethod
    def get_members(journal):
        return EditorialBoardMember.objects.filter(journal_id=journal.pk)


editorial_board_section = EditorialBoardSection()


class EditorialBoardDisplayForm(WebsiteSectionForm):
    section = editorial_board_section
