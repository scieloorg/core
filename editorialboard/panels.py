from wagtail.admin.panels import Panel
from wagtail.permissions import policy_registry

from editorialboard.models import EditorialBoardMember

# clean_name é fixo na aba: vem do heading, que é traduzido, e forma a âncora


class MembersTab(Panel):
    """Membros cadastrados, editados um por vez."""

    clean_name = "members"

    class BoundPanel(Panel.BoundPanel):
        template_name = "editorialboard/admin/members_tab.html"

        def get_context_data(self, parent_context=None):
            context = super().get_context_data(parent_context)
            policy = policy_registry.get_by_type(EditorialBoardMember)
            viewset = EditorialBoardMember.snippet_viewset
            context.update(
                members=EditorialBoardMember.objects.filter(
                    journal_id=self.instance.pk
                ).with_roles(),
                can_add=policy.user_has_permission(self.request.user, "add"),
                can_change=policy.user_has_permission(self.request.user, "change"),
                add_url_name=viewset.get_url_name("add"),
                edit_url_name=viewset.get_url_name("edit"),
            )
            return context
