from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import Http404, StreamingHttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils.functional import cached_property
from django.utils.translation import gettext_lazy as _
from django.views.generic import FormView, View
from wagtail.admin.views.generic.base import WagtailAdminTemplateMixin
from wagtail.admin.widgets.button import Button
from wagtail.snippets.views.snippets import (
    CreateView,
    DeleteView,
    EditView,
    IndexView,
    InspectView,
    SnippetViewSet,
)

from doi_manager import choices
from doi_manager.forms import DOIDepositRequestForm
from doi_manager.permissions import filter_by_user


class CommonControlFieldSaveMixin:
    """
    Grava creator (criação) ou updated_by (edição) com o usuário da
    requisição
    """

    def save_instance(self):
        if self.form.instance.pk:
            self.form.instance.updated_by = self.request.user
        else:
            self.form.instance.creator = self.request.user
        return super().save_instance()


class UserScopedCreateView(CommonControlFieldSaveMixin, CreateView):
    pass


class CommonControlFieldEditView(CommonControlFieldSaveMixin, EditView):
    pass


class CommonControlFieldSnippetViewSet(SnippetViewSet):
    """
    ViewSet sem restrição por periódico (por exemplo, a tabela de taxas),
    que grava creator e updated_by
    """

    add_view_class = UserScopedCreateView
    edit_view_class = CommonControlFieldEditView


class UserScopedObjectMixin:
    """
    Nega acesso a objetos fora do escopo do usuário (ver
    doi_manager.permissions.filter_by_user)
    """

    journal_lookup = None
    user_lookup = None

    def get_object(self, queryset=None):
        obj = super().get_object(queryset)
        allowed = filter_by_user(
            type(obj).objects.filter(pk=obj.pk),
            self.request.user,
            self.journal_lookup,
            self.user_lookup,
        )
        if not allowed.exists():
            raise PermissionDenied
        return obj


class UserScopedEditView(UserScopedObjectMixin, CommonControlFieldSaveMixin, EditView):
    pass


class UserScopedDeleteView(UserScopedObjectMixin, DeleteView):
    pass


class UserScopedInspectView(UserScopedObjectMixin, InspectView):
    pass


class UserScopedViewSet(SnippetViewSet):
    """
    ViewSet cujos registros são restritos aos periódicos do usuário
    (journal_lookup: caminho do modelo até o periódico; user_lookup: caminho
    até o usuário vinculado, opcional)
    """

    journal_lookup = None
    user_lookup = None
    add_view_class = UserScopedCreateView
    edit_view_class = UserScopedEditView
    delete_view_class = UserScopedDeleteView
    inspect_view_class = UserScopedInspectView

    def get_queryset(self, request):
        return filter_by_user(
            self.model.objects.all(), request.user, self.journal_lookup, self.user_lookup
        )

    def get_scope_kwargs(self):
        return {"journal_lookup": self.journal_lookup, "user_lookup": self.user_lookup}

    def get_edit_view_kwargs(self, **kwargs):
        return super().get_edit_view_kwargs(**self.get_scope_kwargs(), **kwargs)

    def get_delete_view_kwargs(self, **kwargs):
        return super().get_delete_view_kwargs(**self.get_scope_kwargs(), **kwargs)

    def get_inspect_view_kwargs(self, **kwargs):
        return super().get_inspect_view_kwargs(**self.get_scope_kwargs(), **kwargs)


# ==============================================================================
# DEPÓSITO: DISPARO MANUAL
# ==============================================================================

DEPOSIT_JOURNAL_LOOKUP = "crossref_configuration__journal_periods__journal"
DEPOSIT_USER_LOOKUP = "crossref_configuration__crossref_accounts__users"
PREFIX_JOURNAL_LOOKUP = "journal_periods__journal"
PREFIX_USER_LOOKUP = "crossref_accounts__users"


class DOIDepositRequestView(WagtailAdminTemplateMixin, FormView):
    """
    Disparo manual do depósito de uma lista de artigos (PID v2, PID v3 ou
    DOI), pela primeira vez ou reprocessando. O prefixo de cada artigo vem do
    histórico de prefixos do periódico (ou do prefixo informado); só são
    depositados os artigos de prefixos em que o usuário pode depositar
    """

    form_class = DOIDepositRequestForm
    template_name = "wagtailadmin/generic/form.html"
    page_title = _("Request DOI deposit")
    header_icon = "upload"

    def dispatch(self, request, *args, **kwargs):
        # Evita importação circular
        from doi_manager.deposit import get_prefixes_user_can_deposit

        if not get_prefixes_user_can_deposit(request.user).exists():
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)

    def get_form_kwargs(self):
        return {**super().get_form_kwargs(), "user": self.request.user}

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            action_url=reverse("doi_manager:deposit_request"),
            submit_button_label=_("Deposit"),
            submit_button_active_label=_("Depositing…"),
            **kwargs,
        )

    def get_articles_allowed(self, articles, crossref_configuration=None):
        """
        Separa os artigos cujo prefixo (pelo histórico do periódico) permite
        o depósito pelo usuário. Artigos sem prefixo aplicável entram, para
        que o depósito "não aplicável" registre o motivo
        """
        # Evita importação circular
        from doi_manager.deposit import DepositNotApplicable, get_main_doi
        from doi_manager.models import CrossrefAccount

        allowed = []
        not_allowed = []
        permissions = {}
        for article in articles:
            try:
                prefix = get_main_doi(article, crossref_configuration)[1]
            except DepositNotApplicable:
                prefix = crossref_configuration
            key = prefix.pk if prefix else None
            if key not in permissions:
                permissions[key] = CrossrefAccount.user_can_deposit(self.request.user, prefix)
            if permissions[key]:
                allowed.append(article)
            else:
                not_allowed.append(article)
        return allowed, not_allowed

    def form_valid(self, form):
        # Evita importação circular
        from doi_manager.deposit import find_articles
        from doi_manager.tasks import task_deposit_article

        crossref_configuration = form.cleaned_data["crossref_configuration"]
        articles, not_found = find_articles(form.cleaned_data["identifiers"])
        articles, not_allowed = self.get_articles_allowed(articles, crossref_configuration)
        for article in articles:
            task_deposit_article.apply_async(
                kwargs=dict(
                    article_id=article.pk,
                    crossref_configuration_id=(
                        crossref_configuration.pk if crossref_configuration else None
                    ),
                    user_id=self.request.user.pk,
                    trigger=choices.DEPOSIT_TRIGGER_MANUAL,
                    skip_deposited=form.skip_deposited,
                )
            )
        if articles:
            messages.success(
                self.request,
                _("DOI deposit requested for %(n)s articles") % {"n": len(articles)},
            )
        if not_found:
            messages.warning(
                self.request,
                _("Articles not found: %(items)s") % {"items": ", ".join(not_found)},
            )
        if not_allowed:
            messages.warning(
                self.request,
                _("You cannot deposit the DOI prefix of: %(items)s")
                % {"items": ", ".join(a.pid_v2 or a.pid_v3 or str(a.pk) for a in not_allowed)},
            )
        return redirect("wagtailsnippets_doi_manager_doideposit:list")


class ConfirmActionView(WagtailAdminTemplateMixin, FormView):
    """
    Confirmação (GET) e execução (POST) de uma ação sobre um registro
    """

    form_class = forms.Form
    template_name = "doi_manager/confirm_action.html"
    header_icon = "upload"
    submit_button_label = _("Confirm")
    confirmation_message = ""

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            action_url=self.request.path,
            submit_button_label=self.submit_button_label,
            confirmation_message=self.confirmation_message,
            **kwargs,
        )


class DOIDepositActionView(ConfirmActionView):
    """
    Ações sobre o depósito: depositar de novo o artigo (deposit_again) ou
    consultar o resultado na Crossref (check_status). Exige o depósito no
    escopo do usuário e conta Crossref autorizada no prefixo
    """

    actions = {
        "deposit_again": (
            _("Deposit again"),
            _("A new deposit of the article will be created and sent to Crossref."),
        ),
        "check_status": (
            _("Check status"),
            _("The result of the deposit will be requested to Crossref."),
        ),
    }

    def dispatch(self, request, pk, action):
        # Evita importação circular
        from doi_manager.models import CrossrefAccount, DOIDeposit

        if action not in self.actions:
            raise Http404
        self.action = action
        self.deposit = get_object_or_404(
            filter_by_user(
                DOIDeposit.objects.all(),
                request.user,
                DEPOSIT_JOURNAL_LOOKUP,
                DEPOSIT_USER_LOOKUP,
            ),
            pk=pk,
        )
        if not CrossrefAccount.user_can_deposit(
            request.user, self.deposit.crossref_configuration
        ):
            raise PermissionDenied
        self.page_title, self.confirmation_message = self.actions[action]
        self.page_subtitle = str(self.deposit)
        self.submit_button_label = self.page_title
        return super().dispatch(request, pk=pk, action=action)

    def form_valid(self, form):
        # Evita importação circular
        from doi_manager.tasks import task_check_deposit_status, task_deposit_article

        deposit = self.deposit
        if self.action == "deposit_again":
            if not deposit.article_id:
                messages.error(self.request, _("The deposit has no article"))
            else:
                task_deposit_article.apply_async(
                    kwargs=dict(
                        article_id=deposit.article_id,
                        crossref_configuration_id=deposit.crossref_configuration_id,
                        user_id=self.request.user.pk,
                        trigger=choices.DEPOSIT_TRIGGER_MANUAL,
                        skip_deposited=False,
                    )
                )
                messages.success(self.request, _("DOI deposit requested"))
        elif deposit.status != choices.DEPOSIT_STATUS_SUBMITTED:
            messages.error(self.request, _("Only submitted deposits have a result to check"))
        else:
            task_check_deposit_status.apply_async(
                kwargs=dict(deposit_id=deposit.pk, user_id=self.request.user.pk, retry=False)
            )
            messages.success(self.request, _("Result requested to Crossref"))
        return redirect("wagtailsnippets_doi_manager_doideposit:edit", deposit.pk)


class CrossRefConfigurationRunDepositView(ConfirmActionView):
    """
    Disparo manual do depósito automático de um prefixo (mesmo com o
    depósito automático desligado)
    """

    page_title = _("Run DOI deposit now")
    confirmation_message = _(
        "The articles of the journals of this prefix updated since the last "
        "automatic deposit will be deposited. Articles already deposited with "
        "success are skipped."
    )
    submit_button_label = _("Run DOI deposit now")

    def dispatch(self, request, pk):
        # Evita importação circular
        from doi_manager.models import CrossrefAccount, CrossRefConfiguration

        self.crossref_configuration = get_object_or_404(
            filter_by_user(
                CrossRefConfiguration.objects.all(),
                request.user,
                PREFIX_JOURNAL_LOOKUP,
                PREFIX_USER_LOOKUP,
            ),
            pk=pk,
        )
        if not CrossrefAccount.user_can_deposit(request.user, self.crossref_configuration):
            raise PermissionDenied
        self.page_subtitle = str(self.crossref_configuration)
        return super().dispatch(request, pk=pk)

    def form_valid(self, form):
        # Evita importação circular
        from doi_manager.tasks import task_auto_deposit

        task_auto_deposit.apply_async(
            kwargs=dict(
                user_id=self.request.user.pk,
                crossref_configuration_ids=[self.crossref_configuration.pk],
            )
        )
        messages.success(self.request, _("DOI deposit requested"))
        return redirect("wagtailsnippets_doi_manager_crossrefconfiguration:list")


class DOIDepositIndexView(IndexView):
    """
    Lista de depósitos com os botões de disparo manual
    """

    @cached_property
    def header_more_buttons(self):
        buttons = list(super().header_more_buttons)
        buttons.append(
            Button(
                _("Request DOI deposit"),
                url=reverse("doi_manager:deposit_request"),
                icon_name="upload",
                priority=10,
            )
        )
        buttons.append(
            Button(
                _("DOI registration results"),
                url=reverse("doi_manager_reports:results"),
                icon_name="list-ul",
                priority=20,
            )
        )
        buttons.append(
            Button(
                _("DOI expenses"),
                url=reverse("doi_manager_reports:expenses"),
                icon_name="table",
                priority=30,
            )
        )
        return buttons

    def get_list_more_buttons(self, instance):
        buttons = list(super().get_list_more_buttons(instance))
        if instance.article_id:
            buttons.append(
                Button(
                    _("Deposit again"),
                    url=reverse("doi_manager:deposit_action", args=[instance.pk, "deposit_again"]),
                    icon_name="upload",
                    priority=50,
                )
            )
        if instance.status == choices.DEPOSIT_STATUS_SUBMITTED:
            buttons.append(
                Button(
                    _("Check status"),
                    url=reverse("doi_manager:deposit_action", args=[instance.pk, "check_status"]),
                    icon_name="resubmit",
                    priority=60,
                )
            )
        return buttons


class CrossRefConfigurationIndexView(IndexView):
    def get_list_more_buttons(self, instance):
        buttons = list(super().get_list_more_buttons(instance))
        buttons.append(
            Button(
                _("Run DOI deposit now"),
                url=reverse("doi_manager:run_deposit", args=[instance.pk]),
                icon_name="upload",
                priority=50,
            )
        )
        return buttons


# ==============================================================================
# RESULTADOS
# ==============================================================================


class DOIExportIdView(View):
    """
    Lista de DOIs e PIDs no formato ID do ISIS (export2id do doi_request),
    com os filtros do relatório de resultados
    """

    def get(self, request):
        # Evita importação circular
        from doi_manager.reports import DOIReportView, export_id_lines, get_export_id_items

        if not DOIReportView.permission_policy.user_has_any_permission(
            request.user, DOIReportView.any_permission_required
        ):
            raise PermissionDenied
        lines = export_id_lines(get_export_id_items(request))
        response = StreamingHttpResponse(
            (f"{line}\r\n" for line in lines), content_type="text/plain; charset=utf-8"
        )
        response["Content-Disposition"] = 'attachment; filename="doi.id"'
        return response


class DOIDepositInspectView(UserScopedInspectView):
    """
    Detalhes do depósito (página deposit do doi_request): dados do depósito,
    DOIs e resultado, linha do tempo, XML enviado e respostas da Crossref
    """

    template_name = "doi_manager/deposit_inspect.html"
    max_xml_size = 1024 * 1024

    def get_deposit_xml(self):
        deposit_file = self.object.deposit_file
        if not deposit_file:
            return None
        try:
            deposit_file.open("rb")
            try:
                content = deposit_file.read(self.max_xml_size + 1)
            finally:
                deposit_file.close()
        except (OSError, ValueError):
            return _("Unable to read the deposit XML")
        text = content[: self.max_xml_size].decode("utf-8", errors="replace")
        if len(content) > self.max_xml_size:
            text += "\n…"
        return text

    @cached_property
    def can_deposit(self):
        # Evita importação circular
        from doi_manager.models import CrossrefAccount

        return CrossrefAccount.user_can_deposit(
            self.request.user, self.object.crossref_configuration
        )

    def get_action_urls(self):
        urls = []
        if not self.can_deposit:
            return urls
        if self.object.article_id:
            urls.append(
                (
                    _("Deposit again"),
                    reverse("doi_manager:deposit_action", args=[self.object.pk, "deposit_again"]),
                    "upload",
                )
            )
        if self.object.status == choices.DEPOSIT_STATUS_SUBMITTED:
            urls.append(
                (
                    _("Check status"),
                    reverse("doi_manager:deposit_action", args=[self.object.pk, "check_status"]),
                    "resubmit",
                )
            )
        return urls

    @cached_property
    def header_more_buttons(self):
        buttons = list(super().header_more_buttons)
        for priority, (label, url, icon) in enumerate(self.get_action_urls(), start=30):
            buttons.append(Button(label, url=url, icon_name=icon, priority=priority))
        return buttons

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        deposit = self.object
        context.update(
            deposit=deposit,
            items=deposit.items.select_related("article", "journal"),
            events=deposit.events.all(),
            deposit_xml=self.get_deposit_xml(),
            action_urls=self.get_action_urls(),
        )
        return context
