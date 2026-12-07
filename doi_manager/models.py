from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import BooleanField, Case, Exists, OuterRef, Q, Value, When
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from modelcluster.fields import ParentalKey
from modelcluster.models import ClusterableModel
from wagtail.admin.panels import FieldPanel, InlinePanel, MultiFieldPanel
from wagtailautocomplete.edit_handlers import AutocompletePanel

from core.forms import CoreAdminModelForm
from core.models import CommonControlField

from . import choices, credentials
from .crossref_client import CrossrefClient
from .exceptions import DOIRegistrationFeeNotFoundError
from .forms import DOIDepositForm, DOIInvoiceForm
from .panels import DOIDepositEventsPanel, DOIInvoiceLinesPanel


class DOIDepositor(CommonControlField):
    """
    Responsável pelo depósito de DOI (membro da Crossref).

    O responsável pode ter um ou mais prefixos (CrossRefConfiguration). Os
    dados de depositor e registrant entram no XML de depósito.
    """

    name = models.CharField(_("Name"), max_length=255)
    crossref_member_id = models.CharField(
        _("Crossref member ID"), max_length=20, null=True, blank=True
    )
    depositor_name = models.CharField(
        _("Depositor Name"), max_length=64, null=True, blank=True
    )
    depositor_email_address = models.EmailField(
        _("Depositor e-mail"), max_length=64, null=True, blank=True
    )
    registrant = models.CharField(
        _("Registrant"), max_length=64, null=True, blank=True
    )
    billing_contact_name = models.CharField(
        _("Billing contact name"), max_length=255, null=True, blank=True
    )
    billing_email_address = models.EmailField(
        _("Billing e-mail"), max_length=64, null=True, blank=True
    )
    notes = models.TextField(_("Notes"), null=True, blank=True)
    is_active = models.BooleanField(_("Active"), default=True)

    base_form_class = CoreAdminModelForm
    panels = [
        FieldPanel("name"),
        FieldPanel("crossref_member_id"),
        FieldPanel("depositor_name"),
        FieldPanel("depositor_email_address"),
        FieldPanel("registrant"),
        FieldPanel("billing_contact_name"),
        FieldPanel("billing_email_address"),
        FieldPanel("notes"),
        FieldPanel("is_active"),
    ]

    autocomplete_search_field = "name"

    class Meta:
        verbose_name = _("DOI depositor")
        verbose_name_plural = _("DOI depositors")
        ordering = ["name"]

    def __str__(self):
        return self.name

    def autocomplete_label(self):
        return str(self)


class CrossRefConfiguration(CommonControlField, ClusterableModel):
    """
    Prefixo de DOI e seu responsável pelo depósito.

    Um prefixo pode ser usado por um periódico (depósito no nível do
    periódico) ou por um conjunto de periódicos (ver JournalDOIPrefix).

    Cada prefixo tem a sua configuração de depósito (no doi_request, uma
    instalação por prefixo, configurada por variáveis de ambiente): depósito
    automático ligado / desligado, conta Crossref usada, servidor (produção
    ou teste), política de Crossmark e criação de DOI para artigos sem DOI.
    """

    prefix = models.CharField(_("Prefix"), null=True, blank=True, max_length=10)
    depositor = models.ForeignKey(
        DOIDepositor,
        verbose_name=_("DOI depositor"),
        related_name="prefixes",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    # dados do depositor anteriores a DOIDepositor; usados somente se o
    # prefixo não tem depositor
    depositor_name = models.CharField(_("Depositor Name"), null=True, blank=True, max_length=64)
    depositor_email_address = models.EmailField(_("Depositor e-mail"), null=True, blank=True, max_length=64)
    registrant = models.CharField(_("Registrant"), null=True, blank=True, max_length=64)

    # configuração do depósito
    auto_deposit = models.BooleanField(
        _("Automatic deposit"),
        default=False,
        help_text=_(
            "Deposit periodically the DOI of the articles of the journals "
            "of this prefix. The deposit can also be triggered manually."
        ),
    )
    deposit_account = models.ForeignKey(
        "CrossrefAccount",
        verbose_name=_("Crossref account for the deposit"),
        related_name="+",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        help_text=_(
            "Used by the automatic deposit and when the user who triggers "
            "the deposit has no Crossref account with password"
        ),
    )
    crossref_server = models.CharField(
        _("Crossref server"),
        max_length=16,
        choices=choices.CROSSREF_SERVER,
        default=choices.CROSSREF_SERVER_PRODUCTION,
    )
    crossmark_policy = models.CharField(
        _("Crossmark policy (URL or DOI)"), max_length=255, null=True, blank=True
    )
    suggest_doi = models.BooleanField(
        _("Create DOI for articles without DOI"),
        default=False,
        help_text=_("The DOI is the prefix followed by the article PID v2"),
    )
    last_auto_deposit_at = models.DateTimeField(
        _("Last automatic deposit"), null=True, blank=True
    )

    base_form_class = CoreAdminModelForm
    panels = [
        FieldPanel("prefix"),
        AutocompletePanel("depositor"),
        MultiFieldPanel(
            [
                FieldPanel("auto_deposit"),
                FieldPanel("deposit_account"),
                FieldPanel("crossref_server"),
                FieldPanel("crossmark_policy"),
                FieldPanel("suggest_doi"),
                FieldPanel("last_auto_deposit_at", read_only=True),
            ],
            heading=_("Deposit settings"),
        ),
        InlinePanel("journal_periods", label=_("Journal")),
    ]

    autocomplete_search_field = "prefix"

    class Meta:
        verbose_name = _("DOI prefix")
        verbose_name_plural = _("DOI prefixes")

    def __str__(self):
        return self.prefix or ""

    def autocomplete_label(self):
        return str(self)

    @property
    def level(self):
        """
        Nível do depósito: periódico (o prefixo é usado por um periódico) ou
        conjunto de periódicos
        """
        n_journals = self.journal_periods.values("journal").distinct().count()
        if n_journals > 1:
            return _("Journal set")
        if n_journals == 1:
            return _("Journal")
        return None

    def clean(self):
        super().clean()
        account = self.deposit_account
        if account and self.pk and not account.prefixes.filter(pk=self.pk).exists():
            raise ValidationError(
                {"deposit_account": _("The Crossref account is not allowed in this prefix")}
            )
        if self.auto_deposit and not (account and account.is_active):
            raise ValidationError(
                {
                    "deposit_account": _(
                        "Inform an active Crossref account for the automatic deposit"
                    )
                }
            )

    def get_deposit_account(self, user=None):
        """
        Conta Crossref usada no depósito: a conta com senha do usuário
        autorizada no prefixo; senão, a conta do prefixo (deposit_account)
        """
        if user and user.is_authenticated:
            account = (
                CrossrefAccount.objects.filter(is_active=True, users=user, prefixes=self)
                .filter(
                    Q(password_env_var__gt="") | Q(password_secret_file__gt="")
                )
                .first()
            )
            if account:
                return account
        if self.deposit_account and self.deposit_account.is_active:
            return self.deposit_account

    @property
    def data(self):
        source = self.depositor or self
        return {
            "depositor_name": source.depositor_name or "depositor_name",
            "depositor_email_address": source.depositor_email_address or "depositor_email_address",
            "registrant": source.registrant or "registrant",
            "crossmark_policy": self.crossmark_policy,
        }

    @classmethod
    def get_data(cls, prefix):
        try:
            return cls.objects.select_related("depositor").get(prefix=prefix).data
        except cls.DoesNotExist:
            return cls().data


class JournalDOIPrefix(CommonControlField):
    """
    Prefixo de DOI usado por um periódico em um período.

    Ao longo do tempo o periódico pode ter prefixos diferentes, pois o
    prefixo é associado ao responsável pelo depósito, que pode mudar.
    start_date vazio: desde o início; end_date vazio: até o momento.
    """

    crossref_configuration = ParentalKey(
        CrossRefConfiguration,
        verbose_name=_("DOI prefix"),
        related_name="journal_periods",
        on_delete=models.CASCADE,
    )
    journal = models.ForeignKey(
        "journal.Journal",
        verbose_name=_("Journal"),
        related_name="doi_prefixes",
        on_delete=models.CASCADE,
    )
    start_date = models.DateField(_("Start date"), null=True, blank=True)
    end_date = models.DateField(_("End date"), null=True, blank=True)

    base_form_class = CoreAdminModelForm
    panels = [
        AutocompletePanel("journal"),
        FieldPanel("start_date"),
        FieldPanel("end_date"),
    ]

    class Meta:
        verbose_name = _("Journal DOI prefix")
        verbose_name_plural = _("Journal DOI prefixes")
        ordering = ["journal", "start_date"]

    def __str__(self):
        return f"{self.journal} - {self.crossref_configuration} ({self.start_date or '...'} - {self.end_date or '...'})"

    def clean(self):
        super().clean()
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValidationError(
                {"end_date": _("End date must be equal to or after start date")}
            )
        if self.journal_id and self.overlapping().exists():
            raise ValidationError(
                _("The journal already has a DOI prefix in this period")
            )

    @staticmethod
    def period_filter(start_date=None, end_date=None):
        """
        Filtro dos períodos que se sobrepõem a [start_date, end_date]
        (datas vazias são ilimitadas)
        """
        q = Q()
        if end_date:
            q &= Q(start_date__isnull=True) | Q(start_date__lte=end_date)
        if start_date:
            q &= Q(end_date__isnull=True) | Q(end_date__gte=start_date)
        return q

    def overlapping(self):
        qs = JournalDOIPrefix.objects.filter(
            self.period_filter(self.start_date, self.end_date),
            journal_id=self.journal_id,
        )
        if self.pk:
            qs = qs.exclude(pk=self.pk)
        return qs

    @classmethod
    def get_crossref_configuration(cls, journal, date):
        """
        Retorna o prefixo (CrossRefConfiguration) usado pelo periódico na
        data informada ou None
        """
        item = (
            cls.objects.filter(cls.period_filter(date, date), journal=journal)
            .select_related("crossref_configuration__depositor")
            .first()
        )
        return item.crossref_configuration if item else None


class CrossrefAccount(CommonControlField):
    """
    Conta (usuário / e-mail) no sistema da Crossref usada para depositar.

    A permissão de gerir os depósitos de um prefixo vem da conta: só os
    usuários do sistema vinculados a uma conta autorizada no prefixo (users)
    podem realizar e alterar os depósitos (além dos superusuários).

    A senha não é guardada no banco: password_source indica onde está a
    senha (variável de ambiente ou arquivo de segredo) e password_env_var /
    password_secret_file a referência a ela (ver doi_manager.credentials).
    """

    depositor = models.ForeignKey(
        DOIDepositor,
        verbose_name=_("DOI depositor"),
        related_name="crossref_accounts",
        on_delete=models.CASCADE,
    )
    login = models.CharField(_("Crossref login (user or e-mail)"), max_length=100)
    role = models.CharField(_("Crossref role"), max_length=100, null=True, blank=True)
    password_source = models.CharField(
        _("Password source"),
        max_length=16,
        choices=choices.PASSWORD_SOURCE,
        default=choices.PASSWORD_SOURCE_ENV_VAR,
        help_text=_("The password is not stored in the database"),
    )
    password_env_var = models.CharField(
        _("Environment variable with the password"),
        max_length=100,
        null=True,
        blank=True,
        help_text=_("The password is not stored in the database"),
    )
    password_secret_file = models.CharField(
        _("Secret file with the password"),
        max_length=255,
        null=True,
        blank=True,
        help_text=_("File name in the secrets directory (for example, /run/secrets)"),
    )
    prefixes = models.ManyToManyField(
        CrossRefConfiguration,
        verbose_name=_("DOI prefixes"),
        related_name="crossref_accounts",
        blank=True,
    )
    users = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        verbose_name=_("Users allowed to deposit"),
        related_name="crossref_accounts",
        blank=True,
    )
    is_active = models.BooleanField(_("Active"), default=True)

    base_form_class = CoreAdminModelForm
    panels = [
        AutocompletePanel("depositor"),
        FieldPanel("login"),
        FieldPanel("role"),
        FieldPanel("password_source"),
        FieldPanel("password_env_var"),
        FieldPanel("password_secret_file"),
        AutocompletePanel("prefixes"),
        FieldPanel("users"),
        FieldPanel("is_active"),
    ]

    class Meta:
        verbose_name = _("Crossref account")
        verbose_name_plural = _("Crossref accounts")
        unique_together = [("depositor", "login")]

    def __str__(self):
        return f"{self.login} ({self.depositor})"

    def clean(self):
        super().clean()
        if not (self.password_env_var or self.password_secret_file):
            # conta sem senha configurada: serve para autorizar usuários, mas
            # não para o depósito automático
            return
        errors = credentials.check_password_reference(
            self.password_source, self.password_env_var, self.password_secret_file
        )
        if errors:
            raise ValidationError(errors)

    @property
    def password(self):
        """
        Senha lida na origem configurada (CrossrefPasswordError se não houver)
        """
        return credentials.get_password(
            self.password_source, self.password_env_var, self.password_secret_file
        )

    def get_client(self, server=None):
        """
        Cliente da Crossref autenticado com esta conta
        """
        return CrossrefClient(self.login, self.password, server=server)

    @classmethod
    def user_can_deposit(cls, user, crossref_configuration):
        """
        Indica se o usuário pode realizar / alterar depósitos no prefixo
        """
        if not user or not user.is_authenticated:
            return False
        if user.is_superuser:
            return True
        return cls.objects.filter(
            is_active=True, users=user, prefixes=crossref_configuration
        ).exists()


class DOIDeposit(CommonControlField, ClusterableModel):
    """
    Depósito (submissão) de DOI na Crossref: um lote (doi_batch_id) de
    registros de um prefixo.

    Guarda o XML enviado, a resposta da Crossref e, em items, o resultado de
    cada DOI. O responsável pelo depósito é registrado no momento do
    depósito, pois o responsável pelo prefixo pode mudar.

    Os depósitos automáticos e os disparados pela interface (ver
    doi_manager.deposit) são de um artigo; events é a linha do tempo.
    """

    crossref_configuration = models.ForeignKey(
        CrossRefConfiguration,
        verbose_name=_("DOI prefix"),
        related_name="deposits",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    depositor = models.ForeignKey(
        DOIDepositor,
        verbose_name=_("DOI depositor"),
        related_name="deposits",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    crossref_account = models.ForeignKey(
        "CrossrefAccount",
        verbose_name=_("Crossref account"),
        related_name="deposits",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    deposited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("Deposited by"),
        related_name="+",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    article = models.ForeignKey(
        "article.Article",
        verbose_name=_("Article"),
        related_name="+",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    trigger = models.CharField(
        _("Trigger"),
        max_length=16,
        choices=choices.DEPOSIT_TRIGGER,
        default=choices.DEPOSIT_TRIGGER_MANUAL,
    )
    batch_id = models.CharField(_("Batch ID"), max_length=64, null=True, blank=True)
    submission_id = models.CharField(
        _("Crossref submission ID"), max_length=64, null=True, blank=True
    )
    deposit_date = models.DateTimeField(_("Deposit date"), null=True, blank=True)
    status = models.CharField(
        _("Status"),
        max_length=16,
        choices=choices.DEPOSIT_STATUS,
        default=choices.DEPOSIT_STATUS_PREPARED,
    )
    deposit_file = models.FileField(
        _("Deposit XML"), upload_to="doi_deposits/", null=True, blank=True
    )
    response = models.TextField(_("Crossref response"), null=True, blank=True)
    feedback = models.TextField(_("Crossref result"), null=True, blank=True)
    last_checked_at = models.DateTimeField(_("Last result check"), null=True, blank=True)
    n_checks = models.PositiveIntegerField(_("Result checks"), default=0)
    notes = models.TextField(_("Notes"), null=True, blank=True)

    base_form_class = DOIDepositForm
    panels = [
        AutocompletePanel("crossref_configuration"),
        FieldPanel("crossref_account"),
        FieldPanel("depositor", read_only=True),
        FieldPanel("deposited_by", read_only=True),
        FieldPanel("article", read_only=True),
        FieldPanel("trigger", read_only=True),
        FieldPanel("batch_id"),
        FieldPanel("submission_id"),
        FieldPanel("deposit_date"),
        FieldPanel("status"),
        FieldPanel("deposit_file"),
        FieldPanel("response"),
        FieldPanel("feedback", read_only=True),
        FieldPanel("last_checked_at", read_only=True),
        FieldPanel("n_checks", read_only=True),
        FieldPanel("notes"),
        InlinePanel("items", label=_("DOI")),
        DOIDepositEventsPanel(heading=_("Events")),
    ]

    class Meta:
        verbose_name = _("DOI deposit")
        verbose_name_plural = _("DOI deposits")
        ordering = ["-deposit_date", "-created"]
        indexes = [
            models.Index(fields=["batch_id"]),
            models.Index(fields=["deposit_date"]),
            models.Index(fields=["status"]),
        ]

    def __str__(self):
        return f"{self.crossref_configuration or ''} {self.batch_id or ''} {self.deposit_date or ''}".strip()

    def save(self, *args, **kwargs):
        # o responsável é o do prefixo no momento do depósito
        if self.depositor_id is None and self.crossref_configuration_id:
            self.depositor_id = self.crossref_configuration.depositor_id
        super().save(*args, **kwargs)

    @property
    def n_items(self):
        return self.items.count()

    @property
    def n_success(self):
        return self.items.filter(status=choices.ITEM_STATUS_SUCCESS).count()

    @property
    def n_failure(self):
        return self.items.filter(status=choices.ITEM_STATUS_FAILURE).count()

    def update_status_from_items(self):
        """
        Atualiza o status do depósito a partir do resultado dos itens já
        processados pela Crossref
        """
        statuses = set(self.items.values_list("status", flat=True))
        if not statuses or choices.ITEM_STATUS_PENDING in statuses:
            return self.status
        if statuses == {choices.ITEM_STATUS_SUCCESS}:
            self.status = choices.DEPOSIT_STATUS_SUCCESS
        elif choices.ITEM_STATUS_SUCCESS in statuses:
            self.status = choices.DEPOSIT_STATUS_PARTIAL
        else:
            self.status = choices.DEPOSIT_STATUS_FAILURE
        self.save()
        return self.status

    def add_event(self, stage, status, title, detail=None):
        return DOIDepositEvent.objects.create(
            deposit=self, stage=stage, status=status, title=title, detail=detail
        )

    def add_article(self, article, doi=None, user=None):
        """
        Adiciona ao depósito o DOI do artigo, com periódico e ano de
        publicação, necessários para o cálculo da fatura
        """
        if not doi:
            doi_obj = article.doi.exclude(value__isnull=True).exclude(value="").first()
            doi = doi_obj.value if doi_obj else None
        if not doi:
            raise ValueError(f"{article} has no DOI")
        return DOIDepositItem.objects.create(
            deposit=self,
            doi=doi,
            article=article,
            creator=user,
        )


class DOIDepositItem(CommonControlField):
    """
    DOI de um depósito, com o resultado do registro na Crossref.

    publication_year define se o registro é recente (current content) ou
    antigo (backfile) para a fatura.
    """

    deposit = ParentalKey(
        DOIDeposit,
        verbose_name=_("DOI deposit"),
        related_name="items",
        on_delete=models.CASCADE,
    )
    doi = models.CharField(_("DOI"), max_length=100)
    article = models.ForeignKey(
        "article.Article",
        verbose_name=_("Article"),
        related_name="+",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    journal = models.ForeignKey(
        "journal.Journal",
        verbose_name=_("Journal"),
        related_name="+",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    record_type = models.CharField(
        _("Record type"),
        max_length=32,
        choices=choices.RECORD_TYPE,
        default=choices.RECORD_TYPE_JOURNAL_ARTICLE,
    )
    publication_year = models.PositiveSmallIntegerField(
        _("Publication year"), null=True, blank=True
    )
    status = models.CharField(
        _("Status"),
        max_length=16,
        choices=choices.ITEM_STATUS,
        default=choices.ITEM_STATUS_PENDING,
    )
    message = models.TextField(_("Message"), null=True, blank=True)
    # resultado da Crossref: True "added" (registro novo), False "updated"
    # (atualização), vazio: indefinido (ver DOIInvoice.annotate_is_update)
    is_new_registration = models.BooleanField(
        _("New registration"), null=True, blank=True
    )
    # DOIs das referências resolvidos pela Crossref: [[número, DOI], ...]
    resolved_citations = models.JSONField(
        _("Resolved citations"), null=True, blank=True
    )

    panels = [
        FieldPanel("doi"),
        FieldPanel("article", read_only=True),
        AutocompletePanel("journal"),
        FieldPanel("record_type"),
        FieldPanel("publication_year"),
        FieldPanel("status"),
        FieldPanel("message"),
        FieldPanel("is_new_registration", read_only=True),
    ]

    class Meta:
        verbose_name = _("DOI deposit item")
        verbose_name_plural = _("DOI deposit items")
        indexes = [
            models.Index(fields=["doi"]),
            models.Index(fields=["status"]),
            models.Index(fields=["publication_year"]),
        ]

    def __str__(self):
        return self.doi

    def save(self, *args, **kwargs):
        if self.article_id is None and self.doi:
            # Evita importação circular
            from article.models import Article

            self.article = Article.objects.filter(doi__value__iexact=self.doi).first()
        if self.article_id:
            if self.journal_id is None:
                self.journal_id = self.article.journal_id
            if self.publication_year is None and self.article.pub_date_year:
                try:
                    self.publication_year = int(self.article.pub_date_year)
                except (TypeError, ValueError):
                    pass
        super().save(*args, **kwargs)

    def content_category(self, current_years=2):
        """
        Registro recente (current content): publicado no ano do depósito ou
        nos current_years anteriores; senão, antigo (backfile).
        Sem ano de publicação, é considerado recente.
        """
        deposit_date = self.deposit.deposit_date
        if not self.publication_year or not deposit_date:
            return choices.CONTENT_CURRENT
        if self.publication_year >= deposit_date.year - current_years:
            return choices.CONTENT_CURRENT
        return choices.CONTENT_BACKFILE


class DOIDepositEvent(models.Model):
    """
    Evento da linha do tempo do depósito (como LogEvent do doi_request)
    """

    deposit = models.ForeignKey(
        DOIDeposit,
        verbose_name=_("DOI deposit"),
        related_name="events",
        on_delete=models.CASCADE,
    )
    created = models.DateTimeField(_("Date"), auto_now_add=True)
    stage = models.CharField(_("Stage"), max_length=16, choices=choices.EVENT_STAGE)
    status = models.CharField(_("Status"), max_length=16, choices=choices.EVENT_STATUS)
    title = models.CharField(_("Event"), max_length=255)
    detail = models.TextField(_("Detail"), null=True, blank=True)

    class Meta:
        verbose_name = _("DOI deposit event")
        verbose_name_plural = _("DOI deposit events")
        ordering = ["created", "pk"]

    def __str__(self):
        return self.title


class DOIRegistrationFee(CommonControlField):
    """
    Taxa de registro de DOI por tipo de registro, válida em um período.

    Registro recente (current content): publicado no ano do depósito ou nos
    current_years anos anteriores; senão, registro antigo (backfile).
    """

    record_type = models.CharField(
        _("Record type"),
        max_length=32,
        choices=choices.RECORD_TYPE,
        default=choices.RECORD_TYPE_JOURNAL_ARTICLE,
    )
    start_date = models.DateField(_("Start date"))
    end_date = models.DateField(_("End date"), null=True, blank=True)
    current_fee = models.DecimalField(
        _("Current content fee"), max_digits=10, decimal_places=2
    )
    backfile_fee = models.DecimalField(
        _("Backfile content fee"), max_digits=10, decimal_places=2
    )
    currency = models.CharField(_("Currency"), max_length=3, default="USD")
    current_years = models.PositiveSmallIntegerField(
        _("Previous years considered current content"), default=2
    )

    base_form_class = CoreAdminModelForm
    panels = [
        FieldPanel("record_type"),
        FieldPanel("start_date"),
        FieldPanel("end_date"),
        FieldPanel("current_fee"),
        FieldPanel("backfile_fee"),
        FieldPanel("currency"),
        FieldPanel("current_years"),
    ]

    class Meta:
        verbose_name = _("DOI registration fee")
        verbose_name_plural = _("DOI registration fees")
        ordering = ["record_type", "-start_date"]

    def __str__(self):
        return f"{self.get_record_type_display()} {self.start_date} - {self.end_date or '...'}"

    def clean(self):
        super().clean()
        if self.end_date and self.end_date < self.start_date:
            raise ValidationError(
                {"end_date": _("End date must be equal to or after start date")}
            )
        overlapping = DOIRegistrationFee.objects.filter(
            JournalDOIPrefix.period_filter(self.start_date, self.end_date),
            record_type=self.record_type,
        )
        if self.pk:
            overlapping = overlapping.exclude(pk=self.pk)
        if overlapping.exists():
            raise ValidationError(
                _("There is already a fee for this record type in this period")
            )

    @classmethod
    def get(cls, record_type, date):
        """
        Taxa do tipo de registro válida na data (DoesNotExist se não houver)
        """
        fee = (
            cls.objects.filter(
                JournalDOIPrefix.period_filter(date, date), record_type=record_type
            )
            .order_by("-start_date")
            .first()
        )
        if not fee:
            raise cls.DoesNotExist(f"{record_type} {date}")
        return fee

    def get_unit_fee(self, category):
        if category == choices.CONTENT_CURRENT:
            return self.current_fee
        if category == choices.CONTENT_BACKFILE:
            return self.backfile_fee
        return Decimal("0")


class DOIInvoice(CommonControlField):
    """
    Fatura dos registros de DOI de um responsável pelo depósito em um
    período (por data do depósito).

    Só o primeiro registro bem-sucedido de cada DOI é cobrado, com a taxa
    de registro recente ou antigo (ver DOIRegistrationFee); depósitos
    posteriores do mesmo DOI são atualizações e não são cobrados.
    """

    depositor = models.ForeignKey(
        DOIDepositor,
        verbose_name=_("DOI depositor"),
        related_name="invoices",
        on_delete=models.PROTECT,
    )
    start_date = models.DateField(_("Start date"))
    end_date = models.DateField(_("End date"))
    status = models.CharField(
        _("Status"),
        max_length=16,
        choices=choices.INVOICE_STATUS,
        default=choices.INVOICE_STATUS_DRAFT,
    )
    currency = models.CharField(_("Currency"), max_length=3, null=True, blank=True)
    total = models.DecimalField(
        _("Total"), max_digits=12, decimal_places=2, null=True, blank=True
    )
    calculated_at = models.DateTimeField(_("Calculated at"), null=True, blank=True)
    notes = models.TextField(_("Notes"), null=True, blank=True)

    base_form_class = DOIInvoiceForm
    panels = [
        AutocompletePanel("depositor"),
        FieldPanel("start_date"),
        FieldPanel("end_date"),
        FieldPanel("status"),
        FieldPanel("notes"),
        FieldPanel("currency", read_only=True),
        FieldPanel("total", read_only=True),
        FieldPanel("calculated_at", read_only=True),
        DOIInvoiceLinesPanel(heading=_("Invoice lines")),
    ]

    class Meta:
        verbose_name = _("DOI invoice")
        verbose_name_plural = _("DOI invoices")
        ordering = ["-start_date", "depositor"]

    def __str__(self):
        return f"{self.depositor} {self.start_date} - {self.end_date}"

    def clean(self):
        super().clean()
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValidationError(
                {"end_date": _("End date must be equal to or after start date")}
            )

    def get_deposited_items(self):
        """
        DOI registrados com sucesso nos depósitos do responsável no período
        """
        return DOIDepositItem.objects.filter(
            status=choices.ITEM_STATUS_SUCCESS,
            deposit__depositor=self.depositor,
            deposit__deposit_date__date__gte=self.start_date,
            deposit__deposit_date__date__lte=self.end_date,
        ).select_related("deposit")

    @staticmethod
    def annotate_is_update(items):
        """
        is_update: o registro não é novo. Vale o resultado da Crossref
        ("added" / "updated", em is_new_registration); se indefinido, é
        atualização se o DOI já tinha sido registrado com sucesso antes (por
        qualquer responsável)
        """
        earlier = DOIDepositItem.objects.filter(
            doi__iexact=OuterRef("doi"),
            status=choices.ITEM_STATUS_SUCCESS,
        ).filter(
            Q(deposit__deposit_date__lt=OuterRef("deposit__deposit_date"))
            | Q(
                deposit__deposit_date=OuterRef("deposit__deposit_date"),
                pk__lt=OuterRef("pk"),
            )
        )
        return items.annotate(
            is_update=Case(
                When(is_new_registration=True, then=Value(False)),
                When(is_new_registration=False, then=Value(True)),
                default=Exists(earlier),
                output_field=BooleanField(),
            )
        )

    def get_missing_fees(self):
        """
        Lista de (record_type, data) dos registros novos sem taxa cadastrada
        """
        missing = set()
        items = self.annotate_is_update(self.get_deposited_items()).filter(
            is_update=False
        )
        for item in items:
            deposit_date = item.deposit.deposit_date.date()
            try:
                DOIRegistrationFee.get(item.record_type, deposit_date)
            except DOIRegistrationFee.DoesNotExist:
                missing.add((item.record_type, deposit_date))
        return sorted(missing)

    def calculate(self, user=None):
        """
        Recalcula as linhas e o total da fatura:

        - registros novos: agrupados por tipo de registro, categoria
          (recente / antigo) e taxa vigente na data do depósito
        - atualizações: quantidade por tipo de registro, sem custo
        """
        lines = {}
        currencies = set()
        missing = set()
        items = self.annotate_is_update(self.get_deposited_items())
        for item in items:
            deposit_date = item.deposit.deposit_date.date()
            if item.is_update:
                key = (item.record_type, choices.INVOICE_LINE_UPDATE, None)
            else:
                try:
                    fee = DOIRegistrationFee.get(item.record_type, deposit_date)
                except DOIRegistrationFee.DoesNotExist:
                    missing.add((item.record_type, deposit_date))
                    continue
                currencies.add(fee.currency)
                category = item.content_category(fee.current_years)
                key = (item.record_type, category, fee)
            lines[key] = lines.get(key, 0) + 1

        if missing:
            raise DOIRegistrationFeeNotFoundError(sorted(missing))
        if len(currencies) > 1:
            raise ValueError(f"DOI registration fees with different currencies: {currencies}")

        self.lines.all().delete()
        total = Decimal("0")
        for (record_type, category, fee), quantity in sorted(
            lines.items(), key=lambda item: (item[0][0], item[0][1], str(item[0][2]))
        ):
            unit_fee = fee.get_unit_fee(category) if fee else Decimal("0")
            amount = unit_fee * quantity
            total += amount
            DOIInvoiceLine.objects.create(
                invoice=self,
                record_type=record_type,
                category=category,
                fee=fee,
                quantity=quantity,
                unit_fee=unit_fee,
                amount=amount,
                creator=user,
            )
        self.total = total
        self.currency = currencies.pop() if currencies else None
        self.calculated_at = timezone.now()
        self.save()
        return self.total


class DOIInvoiceLine(CommonControlField):
    invoice = models.ForeignKey(
        DOIInvoice,
        verbose_name=_("DOI invoice"),
        related_name="lines",
        on_delete=models.CASCADE,
    )
    record_type = models.CharField(
        _("Record type"), max_length=32, choices=choices.RECORD_TYPE
    )
    category = models.CharField(
        _("Category"), max_length=16, choices=choices.INVOICE_LINE_CATEGORY
    )
    fee = models.ForeignKey(
        DOIRegistrationFee,
        verbose_name=_("DOI registration fee"),
        related_name="+",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
    )
    quantity = models.PositiveIntegerField(_("Quantity"))
    unit_fee = models.DecimalField(_("Unit fee"), max_digits=10, decimal_places=2)
    amount = models.DecimalField(_("Amount"), max_digits=12, decimal_places=2)

    class Meta:
        verbose_name = _("DOI invoice line")
        verbose_name_plural = _("DOI invoice lines")
        ordering = ["record_type", "category"]

    def __str__(self):
        return f"{self.get_record_type_display()} - {self.get_category_display()}: {self.quantity}"
