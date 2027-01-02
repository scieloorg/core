"""
Seções da página do periódico que o site mostra a partir do cadastro ou da
página coletada do site clássico, conforme a escolha feita por coleção.
"""

from django import forms
from django.template.loader import render_to_string
from django.utils.html import strip_tags
from django.utils.translation import get_language
from django.utils.translation import gettext_lazy as _
from wagtail.admin.panels import ObjectList, Panel

from core.forms import CoreAdminModelForm
from core.models import Language
from journal.models import AuthorInstructionsHTML, SciELOJournal
from journal.permissions import filter_scielo_journals_by_user


class WebsiteSection:
    choice_field = None  # campo de SciELOJournal com a escolha
    html_model = None  # subclasse de ClassicWebsitePageHTML
    html_name = None  # nome do HTML coletado no contexto do template
    template_name = None
    extra_context = {}
    records_label = None
    records_tab = None  # clean_name da aba do cadastro
    complete_label = None
    no_records_error = None

    def get_records(self, journal, language_code):
        """Contexto do template com o cadastro; sem conteúdo, valores vazios."""
        raise NotImplementedError

    def has_records(self, journal):
        raise NotImplementedError

    def get_summary(self, journal):
        """Situação do cadastro, para ajudar na escolha."""
        raise NotImplementedError

    def get_contents(self, scielo_journal, language_code):
        return (
            self.get_records(scielo_journal.journal, language_code),
            self.html_model.get_extracted_html(scielo_journal, language_code),
        )

    def shows_records(self, scielo_journal, records, html):
        """Se o escolhido não tiver conteúdo, o site mostra o outro."""
        return any(records.values()) and (
            getattr(scielo_journal, self.choice_field) or not html
        )

    def build_context(self, records, html, structured):
        return {
            **(records if structured else dict.fromkeys(records)),
            self.html_name: None if structured else html,
            **self.extra_context,
        }

    def get_context(self, scielo_journal, language_code):
        records, html = self.get_contents(scielo_journal, language_code)
        return self.build_context(
            records, html, self.shows_records(scielo_journal, records, html)
        )

    def render_preview(self, context):
        return render_to_string(
            "journal/admin/section_preview.html",
            {"template_name": self.template_name, **self.extra_context, **context},
        )


class AuthorInstructionsSection(WebsiteSection):
    choice_field = "show_structured_author_instructions"
    html_model = AuthorInstructionsHTML
    html_name = "instructions_html"
    template_name = "journalpage/includes/about/author_instructions.html"
    records_label = _("Instructions by topic")
    records_tab = "topics"
    complete_label = _("Complete the instructions by topic")
    no_records_error = _(
        "Fill in at least one topic, with its language, before showing the instructions by topic."
    )
    topics = (
        "accepted_document_types",
        "authors_contributions",
        "digital_assets",
        "citations_and_references",
        "supp_docs_submission",
        "financing_statement",
        "acknowledgements",
        "additional_information",
    )

    def get_records(self, journal, language_code):
        language = Language.objects.filter(code2=(language_code or "")[:2]).first()
        return {
            topic: getattr(journal, topic).get_object_in_preferred_language(language)
            for topic in self.topics
        }

    def has_records(self, journal, topics=topics):
        return any(
            getattr(journal, topic).filter(language__isnull=False).exists()
            for topic in topics
        )

    def get_summary(self, journal):
        languages = [
            list(getattr(journal, topic).values_list("language", flat=True))
            for topic in self.topics
        ]
        return _(
            "Topics filled in: %(filled)s. "
            "Texts without a language, not shown on the website: %(incomplete)s."
        ) % {
            "filled": sum(any(items) for items in languages),
            "incomplete": sum(items.count(None) for items in languages),
        }


author_instructions_section = AuthorInstructionsSection()


class DisplayChoiceForm(forms.Form):
    """O que o site mostra na seção do periódico em uma coleção."""

    structured = forms.TypedChoiceField(
        coerce=lambda value: value == "True", widget=forms.RadioSelect
    )

    def __init__(self, section, scielo_journal, data=None):
        super().__init__(
            data=data,
            prefix=f"scielo_journal_{scielo_journal.pk}",
            initial={"structured": str(getattr(scielo_journal, section.choice_field))},
        )
        self.section = section
        self.scielo_journal = scielo_journal
        self.fields["structured"].choices = (
            ("False", _("Classic website page")),
            ("True", section.records_label),
        )

    def save(self, user):
        setattr(
            self.scielo_journal,
            self.section.choice_field,
            self.cleaned_data["structured"],
        )
        self.scielo_journal.updated_by = user
        self.scielo_journal.save()


class WebsiteSectionForm(CoreAdminModelForm):
    """Formulário do periódico com um DisplayChoiceForm para cada coleção."""

    section = None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.display_forms = []
        if self.instance.pk and self.for_user:
            self.display_forms = [
                DisplayChoiceForm(
                    self.section, scielo_journal, self.data if self.is_bound else None
                )
                for scielo_journal in filter_scielo_journals_by_user(
                    SciELOJournal.objects.filter(journal=self.instance.pk),
                    self.for_user,
                ).select_related("collection", "journal")
            ]

    def has_records(self):
        return self.section.has_records(self.instance)

    def is_valid(self):
        valid = all(
            [super().is_valid(), *(form.is_valid() for form in self.display_forms)]
        )
        if not valid:
            return False
        for form in self.display_forms:
            if (
                form.has_changed()
                and form.cleaned_data["structured"]
                and not self.has_records()
            ):
                form.add_error("structured", self.section.no_records_error)
                valid = False
        return valid

    def save(self, commit=True):
        instance = super().save(commit=commit)
        for form in self.display_forms:
            if form.has_changed():
                form.save(self.for_user)
        return instance


class AuthorInstructionsForm(WebsiteSectionForm):
    section = author_instructions_section

    def has_records(self):
        """Considera os tópicos enviados junto com a escolha, ainda não gravados."""
        sent = [topic for topic in self.section.topics if topic in self.formsets]
        return any(
            form.cleaned_data.get("language")
            and strip_tags(form.cleaned_data.get("rich_text") or "").strip()
            and not form.cleaned_data.get("DELETE")
            for topic in sent
            for form in self.formsets[topic].forms
        ) or self.section.has_records(
            self.instance, [topic for topic in self.section.topics if topic not in sent]
        )


# clean_name é fixo nas abas: vem do heading, que é traduzido, e forma a âncora


class DisplayTab(Panel):
    """Escolha do que o site mostra em cada coleção, com pré-visualização."""

    clean_name = "display"

    class BoundPanel(Panel.BoundPanel):
        template_name = "journal/admin/display_tab.html"

        def get_context_data(self, parent_context=None):
            context = super().get_context_data(parent_context)
            section = self.form.section
            context.update(
                section=section,
                summary=section.get_summary(self.instance),
                items=[self.get_item(form) for form in self.form.display_forms],
            )
            return context

        def get_item(self, form):
            section = form.section
            records, html = section.get_contents(form.scielo_journal, get_language())
            return {
                "collection": form.scielo_journal.collection,
                "form": form,
                "shows_records": section.shows_records(
                    form.scielo_journal, records, html
                ),
                "options": [
                    {
                        "radio": radio,
                        "structured": structured,
                        "preview": has_content
                        and section.render_preview(
                            section.build_context(records, html, structured)
                        ),
                    }
                    for radio, structured, has_content in zip(
                        form["structured"],
                        (False, True),
                        (bool(html), any(records.values())),
                    )
                ],
            }


class TopicsTab(ObjectList):
    clean_name = "topics"


class ClassicWebsiteTab(Panel):
    """Páginas coletadas do site clássico, somente leitura."""

    clean_name = "classic_website"

    class BoundPanel(Panel.BoundPanel):
        template_name = "journal/admin/classic_website_tab.html"

        def get_context_data(self, parent_context=None):
            context = super().get_context_data(parent_context)
            section = self.form.section
            context["pages"] = [
                {
                    "record": record,
                    "preview": section.render_preview(
                        {section.html_name: record.clean_html}
                    ),
                }
                for record in section.html_model.objects.filter(
                    scielo_journal__in=[
                        form.scielo_journal for form in self.form.display_forms
                    ]
                )
                .select_related("scielo_journal__collection", "scielo_journal__journal")
                .exclude(extracted_html__isnull=True)
                .exclude(extracted_html="")
                .order_by("scielo_journal__collection__main_name", "language")
            ]
            return context
