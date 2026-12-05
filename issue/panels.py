from django.contrib.admin.utils import quote
from django.urls import NoReverseMatch, reverse
from modelcluster.forms import BaseChildFormSet
from wagtail.admin.panels import FieldPanel, InlinePanel, Panel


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


class ReadOnlyChildFormSet(BaseChildFormSet):
    """
    Formset que não altera a relação ao salvar o formulário do pai: não cria,
    não altera e não remove objetos filhos (nem mesmo os que não estão no
    formulário, por exemplo, vinculados por outro processo enquanto o
    formulário estava aberto).
    """

    def full_clean(self):
        # nada a validar: os dados enviados são ignorados
        self._errors = []
        self._non_form_errors = self.error_class()

    def is_valid(self):
        return True

    def has_changed(self):
        return False

    def save(self, commit=True):
        self.new_objects = []
        self.changed_objects = []
        self.deleted_objects = []
        return []


class ReadOnlyInlinePanel(InlinePanel):
    """
    InlinePanel somente leitura: lista os objetos filhos sem permitir
    adicionar, editar, remover ou reordenar.

    Os campos dos filhos devem ser declarados com read_only=True.
    """

    def get_form_options(self):
        options = super().get_form_options()
        options["formsets"][self.relation_name].update(
            formset=ReadOnlyChildFormSet,
            extra=0,
        )
        return options

    class BoundPanel(InlinePanel.BoundPanel):
        template_name = "issue/panels/read_only_inline_panel.html"


def legacy_issues_inline_panel(**kwargs):
    """
    Lista somente leitura dos AMIssue do Issue (collection e pid)
    """
    return ReadOnlyInlinePanel(
        "legacy_issue",
        panels=[
            FieldPanel("collection", read_only=True),
            FieldPanel("pid", read_only=True),
        ],
        **kwargs,
    )
