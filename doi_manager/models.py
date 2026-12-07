import os

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _
from modelcluster.fields import ParentalKey
from modelcluster.models import ClusterableModel
from wagtail.admin.panels import FieldPanel, InlinePanel
from wagtailautocomplete.edit_handlers import AutocompletePanel

from core.forms import CoreAdminModelForm
from core.models import CommonControlField

from . import choices
from .forms import DOIDepositForm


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

    base_form_class = CoreAdminModelForm
    panels = [
        FieldPanel("prefix"),
        AutocompletePanel("depositor"),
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

    @property
    def data(self):
        source = self.depositor or self
        return {
            "depositor_name": source.depositor_name or "depositor_name",
            "depositor_email_address": source.depositor_email_address or "depositor_email_address",
            "registrant": source.registrant or "registrant",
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

    A senha não é guardada no banco: password_env_var indica a variável de
    ambiente que contém a senha da conta.
    """

    depositor = models.ForeignKey(
        DOIDepositor,
        verbose_name=_("DOI depositor"),
        related_name="crossref_accounts",
        on_delete=models.CASCADE,
    )
    login = models.CharField(_("Crossref login (user or e-mail)"), max_length=100)
    role = models.CharField(_("Crossref role"), max_length=100, null=True, blank=True)
    password_env_var = models.CharField(
        _("Environment variable with the password"),
        max_length=100,
        null=True,
        blank=True,
        help_text=_("The password is not stored in the database"),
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
        FieldPanel("password_env_var"),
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

    @property
    def password(self):
        if self.password_env_var:
            return os.environ.get(self.password_env_var)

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
    notes = models.TextField(_("Notes"), null=True, blank=True)

    base_form_class = DOIDepositForm
    panels = [
        AutocompletePanel("crossref_configuration"),
        FieldPanel("crossref_account"),
        FieldPanel("depositor", read_only=True),
        FieldPanel("deposited_by", read_only=True),
        FieldPanel("batch_id"),
        FieldPanel("submission_id"),
        FieldPanel("deposit_date"),
        FieldPanel("status"),
        FieldPanel("deposit_file"),
        FieldPanel("response"),
        FieldPanel("notes"),
        InlinePanel("items", label=_("DOI")),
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

    panels = [
        FieldPanel("doi"),
        FieldPanel("article", read_only=True),
        AutocompletePanel("journal"),
        FieldPanel("record_type"),
        FieldPanel("publication_year"),
        FieldPanel("status"),
        FieldPanel("message"),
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
