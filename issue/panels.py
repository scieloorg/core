from django.contrib.admin.utils import quote
from django.urls import NoReverseMatch, reverse
from wagtail.admin.panels import Panel


class LegacyIssuesPanel(Panel):
    """
    Lista somente leitura dos AMIssue vinculados ao Issue (legacy_issue),
    com link para a tela de edição de cada um. Não altera o form.
    """

    class BoundPanel(Panel.BoundPanel):
        template_name = "issue/panels/legacy_issues.html"

        def get_context_data(self, parent_context=None):
            context = super().get_context_data(parent_context)
            items = []
            if self.instance and self.instance.pk:
                for am_issue in self.instance.legacy_issue.select_related(
                    "collection"
                ).order_by("collection__acron3", "pid"):
                    try:
                        edit_url = reverse(
                            "wagtailsnippets_issue_amissue:edit",
                            args=[quote(am_issue.pk)],
                        )
                    except NoReverseMatch:
                        edit_url = None
                    items.append({"obj": am_issue, "edit_url": edit_url})
            context["items"] = items
            return context
