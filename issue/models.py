from django.utils.functional import cached_property

from django.db import IntegrityError, models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _
from modelcluster.fields import ParentalKey
from modelcluster.models import ClusterableModel
from wagtail.admin.panels import FieldPanel, InlinePanel, ObjectList, TabbedInterface
from wagtail.fields import RichTextField
from wagtail.models import Orderable
from wagtailautocomplete.edit_handlers import AutocompletePanel

from core.models import (
    BaseExporter,
    BaseLegacyRecord,
    CommonControlField,
    Language,
    License,
    CharFieldLangMixin
)
from collection.choices import PLATFORM_STATUS_WITH_LEGACY_KEYS_CREATED_IN_CORE
from core.utils.date_utils import get_date_range
from journal.models import Journal, JournalTableOfContents
from location.models import City
from .exceptions import IssueLegacyKeyConflictError
from .forms import IssueForm
from .panels import LegacyIssuesPanel
from .utils.extract_digits import _get_digits
from tracker.models import UnexpectedEvent


class AMIssue(BaseLegacyRecord):
    """
    Modelo que representa a coleta de dados de Issue na API Article Meta.

    from:
        https://articlemeta.scielo.org/api/v1/issue/?collection={collection}&code={code}"
    """

    pid = models.CharField(
        _("PID"),
        max_length=17,
        blank=True,
        null=True,
    )
    new_record = models.ForeignKey(
        "Issue",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="legacy_issue",
    )

    class Meta:
        verbose_name = _("Legacy issue")
        verbose_name_plural = _("Legacy issues")
        unique_together = [("collection", "pid")]
        indexes = [
            models.Index(
                fields=[
                    "pid",
                ]
            ),
        ]

    # collection e pid são definidos somente pelo sistema (importação do
    # ArticleMeta ou geração automática); campos read_only são excluídos
    # do form, então o usuário não os altera na criação nem na edição.
    panels_legacy_issue = [
        AutocompletePanel("collection", read_only=True),
        FieldPanel("pid", read_only=True),
        FieldPanel("allow_import_from_am"),
        FieldPanel("allow_export_to_am"),
        FieldPanel("status"),
    ]

    panels_articlemeta = [
        FieldPanel("processing_date"),
        FieldPanel("url"),
        FieldPanel("data", read_only=True),
    ]

    edit_handler = TabbedInterface(
        [
            ObjectList(panels_legacy_issue, heading=_("Legacy issue")),
            ObjectList(panels_articlemeta, heading=_("ArticleMeta")),
        ]
    )


class Issue(CommonControlField, ClusterableModel):
    """
    Class that represent an Issue
    """

    journal = models.ForeignKey(
        Journal,
        verbose_name=_("Journal"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    license = models.ManyToManyField(License, blank=True)
    city = models.ForeignKey(City, on_delete=models.SET_NULL, blank=True, null=True)
    number = models.CharField(_("Issue number"), max_length=20, null=True, blank=True)
    volume = models.CharField(_("Issue volume"), max_length=20, null=True, blank=True)
    season = models.CharField(
        _("Issue season"),
        max_length=20,
        null=True,
        blank=True,
        help_text=_("Ex: Jan-Abr."),
    )
    year = models.CharField(_("Issue year"), max_length=4, null=True, blank=True)
    month = models.CharField(_("Issue month"), max_length=20, null=True, blank=True)
    supplement = models.CharField(_("Supplement"), max_length=20, null=True, blank=True)
    markup_done = models.BooleanField(_("Markup done"), default=False)
    order = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        help_text=_(
            "This number controls the order issues appear for a specific year on the website grid"
        ),
    )
    issue_pid_suffix = models.CharField(max_length=4, null=True, blank=True)
    issue_folder = models.CharField(
        _("Issue folder"),
        max_length=20,
        null=True,
        blank=True,
        help_text=_("Format: vXnYsZ (e.g., v10n2s1)"),
    )

    autocomplete_search_field = "journal__title"

    def autocomplete_label(self):
        return str(self)

    base_form_class = IssueForm

    panels_issue = [
        AutocompletePanel("journal"),
        FieldPanel("volume"),
        FieldPanel("number"),
        FieldPanel("supplement"),
        InlinePanel("issue_title", label=_("Issue title")),
    ]

    panels_operation = [
        AutocompletePanel("license"),
        FieldPanel("order"),
        FieldPanel("markup_done"),
        FieldPanel("issue_pid_suffix", read_only=True),
        FieldPanel("issue_folder", read_only=True),
        FieldPanel("creator", read_only=True),
        FieldPanel("updated_by", read_only=True),
    ]

    panels_bibl = [
        AutocompletePanel("city"),
        FieldPanel("season"),
        FieldPanel("month"),
        FieldPanel("year"),
        InlinePanel("bibliographic_strip"),
    ]

    panels_table_of_contents = [
        # NOVO: substitui sections e code_sections
        InlinePanel("table_of_contents", label=_("Table of Contents Sections")),
    ]

    edit_handler = TabbedInterface(
        [
            ObjectList(panels_issue, heading=_("Issue")),
            ObjectList(panels_operation, heading=_("Operation")),
            ObjectList(panels_bibl, heading=_("Bibliographic Strip")),
            ObjectList(panels_table_of_contents, heading=_("Sections")),
        ]
    )

    # Usado somente na edição (IssueEditView): journal, volume, number e
    # supplement ficam somente leitura (campos read_only são excluídos do
    # form, então não são alterados no POST) e a aba Collections lista os
    # AMIssue vinculados.
    panels_issue_for_update = [
        AutocompletePanel("journal", read_only=True),
        FieldPanel("volume", read_only=True),
        FieldPanel("number", read_only=True),
        FieldPanel("supplement", read_only=True),
        InlinePanel("issue_title", label=_("Issue title")),
    ]

    panels_collections = [
        LegacyIssuesPanel(heading=_("Legacy issues")),
    ]

    edit_handler_for_update = TabbedInterface(
        [
            ObjectList(panels_issue_for_update, heading=_("Issue")),
            ObjectList(panels_operation, heading=_("Operation")),
            ObjectList(panels_bibl, heading=_("Bibliographic Strip")),
            ObjectList(panels_table_of_contents, heading=_("Sections")),
            ObjectList(panels_collections, heading=_("Collections")),
        ]
    )

    class Meta:
        verbose_name = _("Issue")
        verbose_name_plural = _("Issues")
        indexes = [
            # Composite indexes for common query patterns
            models.Index(
                fields=["journal", "year", "volume", "number", "supplement"],
                name="issue_journal_identification"
            ),
            models.Index(
                fields=["journal", "markup_done"],
                name="issue_journal_markup_status"
            ),
            # Single field indexes for frequent lookups
            models.Index(
                fields=["journal", "issue_folder"],
                name="issue_journal_folder_idx"
            ),
        ]

    def __str__(self):
        return self.short_identification

    def generate_issue_folder(self):
        """
        Gera o identificador do issue no formato vXnYsZ.
        
        Returns:
            str: String no formato vXnYsZ (ex: v10n2s1, v5n3, n2s1)
        """
        values = (self.volume, self.number, self.supplement)
        labels = ("v", "n", "s")
        return "".join(
            [f"{label}{value}" for label, value in zip(labels, values) if value]
        )

    @property
    def short_identification(self):
        """
        Return a short textual identification for the issue.

        This accessor is intentionally side-effect free with respect to the
        database: it may populate ``self.issue_folder`` in memory if missing,
        but it will not call ``save()``.
        """
        if not self.issue_folder:
            # Lazily compute the folder identifier in memory without persisting.
            self.issue_folder = self.generate_issue_folder()

        issue_folder = self.issue_folder or ""

        if self.journal:
            return f"{self.journal.title} {issue_folder} [{self.journal.collection_acrons}]"
        return f"{issue_folder}"

    def create_legacy_keys(self, user, platform_status_list=None):
        """
        Cria AMIssue (collection, pid) para Issue criado no core, que NÃO
        existe no ArticleMeta.

        Chamado na criação do Issue pelo formulário e, para coleções "new",
        na criação das chaves legadas do Article (Issue criado pelo XML).
        Nos demais fluxos (exportação), AMIssue deve ser apenas consultado
        (get_legacy_keys).

        Equivale a complete_legacy_keys restrito às coleções com
        platform_status em platform_status_list (default:
        PLATFORM_STATUS_WITH_LEGACY_KEYS_CREATED_IN_CORE; as demais recebem
        AMIssue pela importação do ArticleMeta).

        Raises:
            IssueLegacyKeyConflictError: (collection, pid) já pertence a outro
                Issue (as chaves sem conflito são criadas)
        """
        result = self.complete_legacy_keys(
            user,
            platform_status_list=(
                platform_status_list or PLATFORM_STATUS_WITH_LEGACY_KEYS_CREATED_IN_CORE
            ),
        )
        if result["conflicts"]:
            raise IssueLegacyKeyConflictError(self, result["conflicts"])
        return result

    def _matches_am_issue_data(self, am_issue):
        """
        Compara volume, number e supplement do Issue com os dados do
        ArticleMeta registrados no AMIssue (sem coletar dados)
        """
        # Evita importacao circular
        from issue.articlemeta.loader import get_issue_data_from_am_issue

        try:
            am_data = get_issue_data_from_am_issue(am_issue)
        except Exception:
            return False

        def norm(value):
            return (str(value).strip() or None) if value is not None else None

        return all(
            norm(am_data.get(name)) == norm(getattr(self, name))
            for name in ("volume", "number", "supplement")
        )

    def find_am_issue(self, collection, journal_pid):
        """
        Busca, na coleção, o AMIssue que corresponde a este Issue:

        1. pelo pid (journal_pid + year + issue_pid_suffix), vinculado ou não
           a algum Issue
        2. senão, entre os AMIssue sem Issue, com dados do ArticleMeta e pid
           iniciado por journal_pid + year, o que tem os mesmos volume,
           number e supplement (o sufixo do pid gerado no core pode ser
           diferente do sufixo do ArticleMeta)

        Returns:
            AMIssue ou None
        """
        pid = self.build_issue_pid(journal_pid=journal_pid)
        try:
            return AMIssue.get(pid=pid, collection=collection)
        except AMIssue.DoesNotExist:
            pass

        candidates = AMIssue.objects.filter(
            collection=collection,
            pid__startswith=f"{journal_pid}{self.year}",
            new_record__isnull=True,
            data__isnull=False,
        )
        for am_issue in candidates.iterator():
            if self._matches_am_issue_data(am_issue):
                return am_issue
        return None

    def complete_legacy_keys(
        self, user, collection_acron_list=None, platform_status_list=None
    ):
        """
        Completa as chaves legadas (AMIssue) do Issue nas coleções do
        periódico em que o Issue ainda não tem AMIssue:

        - AMIssue existente sem Issue (ver find_am_issue): vincula ao Issue,
          sem alterar seus dados e flags
        - AMIssue existente de outro Issue: conflito, não altera
        - AMIssue inexistente: cria AMIssue com allow_import_from_am=False e
          allow_export_to_am=True, se a coleção pode ter chaves criadas no
          core (ver platform_status_list); nas demais, deve vir da importação
          do ArticleMeta

        Args:
            collection_acron_list: restringe às coleções informadas (opcional)
            platform_status_list: restringe às coleções com estes
                platform_status e cria AMIssue em todas elas. Sem ele, percorre
                todas as coleções e cria somente nas de platform_status="new"

        Returns:
            dict: listas de {"collection", "pid", ...} em linked, created,
            not_found e conflicts
        """
        if not self.journal:
            raise ValueError(f"{self} has no journal")
        if not self.issue_pid_suffix:
            self.issue_pid_suffix = self.generate_issue_pid_suffix()
            self.save()

        create_in = platform_status_list or ("new",)
        result = {"linked": [], "created": [], "not_found": [], "conflicts": []}

        scielo_journals = (
            self.journal.scielojournal_set.select_related("collection")
            .exclude(collection__isnull=True)
            .exclude(collection__in=self.legacy_issue.values("collection_id"))
            .exclude(issn_scielo__isnull=True)
            .exclude(issn_scielo="")
        )
        if collection_acron_list:
            scielo_journals = scielo_journals.filter(
                collection__acron3__in=collection_acron_list
            )
        if platform_status_list:
            scielo_journals = scielo_journals.filter(
                collection__platform_status__in=platform_status_list
            )

        for sj in scielo_journals:
            collection = sj.collection
            am_issue = self.find_am_issue(collection, sj.pid)
            if am_issue:
                item = {"collection": collection.acron3, "pid": am_issue.pid}
                if am_issue.new_record_id is None:
                    self.add_am_issue(user, am_issue)
                    result["linked"].append(item)
                elif am_issue.new_record_id != self.id:
                    item["issue_id"] = am_issue.new_record_id
                    result["conflicts"].append(item)
                continue

            pid = self.build_issue_pid(journal_pid=sj.pid)
            item = {"collection": collection.acron3, "pid": pid}
            if collection.platform_status in create_in:
                AMIssue.create(
                    pid,
                    collection,
                    user=user,
                    new_record=self,
                    allow_import_from_am=False,
                    allow_export_to_am=True,
                )
                result["created"].append(item)
            else:
                result["not_found"].append(item)
        return result

    def mark_legacy_keys_as_managed_in_core(self, user=None):
        # Issue criado ou editado no core (formulário), nunca na importação
        return AMIssue.mark_as_managed_in_core(self.legacy_issue.all(), user)

    def build_issue_pid(self, journal_pid):
        """
        Build the PID for the issue: journal_pid + year + issue_pid_suffix.

        Raises:
            ValueError: If journal_pid, year or issue_pid_suffix is missing.
        """
        if not journal_pid:
            raise ValueError("Issue.build_issue_pid requires: journal_pid")
        if not self.year:
            raise ValueError("Issue.build_issue_pid requires: year")
        if not self.issue_pid_suffix:
            raise ValueError("Issue.build_issue_pid requires: issue_pid_suffix")
        return f"{journal_pid}{self.year}{self.issue_pid_suffix}"

    def get_legacy_keys(self, collection_acron_list=None, is_active=None, allow_export_to_am=None):
        """
        Raises:
            LegacyKeysNotFoundError, LegacyKeysExportNotAllowedError
            (ver BaseLegacyRecord.select_legacy_keys)
        """
        return AMIssue.select_legacy_keys(
            self,
            self.legacy_issue,
            collection_acron_list=collection_acron_list,
            is_active=is_active,
            allow_export_to_am=allow_export_to_am,
        )

    def select_collections(self, collection_acron_list=None, is_activate=None):
        if not self.journal:
            raise ValueError(f"{self} has no journal")
        return self.journal.select_collections(collection_acron_list, is_activate)

    def select_journals(self, collection_acron_list=None):
        if not self.journal:
            raise ValueError(f"{self} has no journal")
        return self.journal.select_items(collection_acron_list)

    @classmethod
    def select_issues(
        cls,
        collection_acron_list=None,
        journal_acron_list=None,
        journal_pid_list=None,
        publication_year=None,
        volume=None,
        number=None,
        supplement=None,
        from_date=None,
        until_date=None,
        days_to_go_back=None,
    ):
        """
        Método para filtrar issues com base em múltiplos critérios.

        Args:
            collection_acron_list: Lista de acrônimos de coleções (via SciELOJournal)
            journal_acron_list: Lista de acrônimos de journals
            publication_year: Ano de publicação
            volume: Volume do issue
            number: Número do issue
            supplement: Suplemento do issue
            from_date: Data inicial de atualização
            until_date: Data final de atualização
            days_to_go_back: Número de dias para voltar

        Returns:
            QuerySet de Issues filtradas
        """
        params = {}
        if collection_acron_list:
            params["journal__scielojournal__collection__acron3__in"] = (
                collection_acron_list
            )
        if journal_acron_list:
            params["journal__scielojournal__journal_acron__in"] = journal_acron_list
        if journal_pid_list:
            params["journal__scielojournal__pid__in"] = journal_pid_list
        if publication_year:
            params["year"] = publication_year
        if volume:
            params["volume"] = volume
        if number:
            params["number"] = number
        if supplement:
            params["supplement"] = supplement
        if from_date or until_date or days_to_go_back:
            from_date_str, until_date_str = get_date_range(
                from_date, until_date, days_to_go_back
            )
            params["updated__range"] = (from_date_str, until_date_str)
        queryset = cls.objects.filter(**params).select_related("journal").distinct()
        if not queryset.exists():
            UnexpectedEvent.create(
                exception=ValueError("No issues found for the given filters"),
                detail={
                    "function": "Issue.select_issues",
                    "params": params,
                },
            )
        return queryset
    
    @property
    def data(self):
        d = dict()
        if self.journal:
            d.update(self.journal.data)
        d.update(
            {
                "issue__number": self.number,
                "issue__volume": self.volume,
                "issue__season": self.season,
                "issue__year": self.year,
                "issue__month": self.month,
                "issue__supplement": self.supplement,
            }
        )
        return d

    @property
    def bibliographic(self):
        return [bs.data for bs in self.bibliographic_strip.all()]

    @classmethod
    def get(
        cls,
        journal,
        year,
        volume=None,
        number=None,
        supplement=None,
    ):
        """
        Get an existing Issue based on journal and issue identification.
        """
        if not journal and not year:
            raise ValueError("Journal and year are required")
        
        params = {'journal': journal}
        if year is not None:
            params['year'] = year
        if number is not None:
            params['number'] = number
        if volume is not None:
            params['volume'] = volume
        if supplement is not None:
            params['supplement'] = supplement
        
        try:
            issue = cls.objects.get(**params)
        except cls.MultipleObjectsReturned:
            issue = cls.objects.filter(**params).order_by("-updated").first()
        except cls.DoesNotExist:
            raise cls.DoesNotExist(f"Issue not found with parameters: {params}")
        
        save = False
        if not issue.issue_folder:
            issue.issue_folder = issue.generate_issue_folder()
            save = True
        if not issue.issue_pid_suffix:
            issue.issue_pid_suffix = issue.generate_issue_pid_suffix()
            save = True
        if not issue.order:
            issue.order = issue.generate_order()
            save = True
        if save:
            issue.save()
        return issue

    @classmethod
    def create(
        cls,
        user,
        journal,
        number,
        volume,
        season,
        year,
        month,
        supplement,
        markup_done=False,
        issue_pid_suffix=None,
        order=None,
        **kwargs
    ):
        """
        Create a new Issue instance.
        """
        if not user:
            raise ValueError("User is required")
            
        issue = cls()
        issue.journal = journal
        issue.number = number
        issue.volume = volume
        issue.season = season
        issue.year = year
        issue.month = month
        issue.supplement = supplement
        issue.markup_done = markup_done
        issue.creator = user
        
        # Set additional fields from kwargs
        for key, value in kwargs.items():
            if hasattr(issue, key):
                setattr(issue, key, value)
        
        # Generate computed fields if not provided
        issue.order = order or issue.generate_order()
        issue.issue_pid_suffix = issue_pid_suffix or issue.generate_issue_pid_suffix()
        issue.issue_folder = issue.generate_issue_folder()
        
        try:
            issue.save()
            return issue
        except IntegrityError:
            # If creation fails due to integrity error, try to get existing
            return cls.get(
                journal=journal,
                year=year,
                volume=volume,
                number=number,
                supplement=supplement
            )

    @classmethod
    def get_or_create(
        cls,
        user,
        journal,
        number,
        volume,
        season,
        year,
        month,
        supplement,
        markup_done=False,
        issue_pid_suffix=None,
        order=None,
        **kwargs
    ):
        """
        Get an existing Issue or create a new one.
        """
        try:
            return cls.get(
                journal=journal,
                year=year,
                volume=volume,
                number=number,
                supplement=supplement
            )
        except cls.DoesNotExist:
            return cls.create(
                user=user,
                journal=journal,
                number=number,
                volume=volume,
                season=season,
                year=year,
                month=month,
                supplement=supplement,
                markup_done=markup_done,
                issue_pid_suffix=issue_pid_suffix,
                order=order,
                **kwargs
            )

    def add_am_issue(self, user, am_issue):
        """
        Adiciona relacionamento com AMIssue (legacy) ao Issue.
        
        Args:
            user: Usuário responsável pela operação
            am_issue: Instância do AMIssue a ser associada
            
        Returns:
            bool: True se associação foi criada/atualizada com sucesso
        """
        if not am_issue:
            return False
            
        try:
            # Verifica se já existe relacionamento
            if am_issue in self.legacy_issue.all():
                return True
                
            # Adiciona relacionamento
            self.legacy_issue.add(am_issue)
            
            # Atualiza AMIssue com referência ao novo Issue
            am_issue.new_record = self
            am_issue.status = "completed"
            am_issue.updated_by = user
            am_issue.save()
            
            return True
            
        except Exception as e:
            import sys
            exc_type, exc_value, exc_traceback = sys.exc_info()
            UnexpectedEvent.create(
                exception=e,
                exc_traceback=exc_traceback,
                detail={
                    "function": "Issue.add_am_issue",
                    "issue": str(self),
                    "am_issue": str(am_issue),
                    "user": str(user),
                }
            )
            return False

    def add_sections(self, user, section_list, collection):
        """
        Adiciona seções ao Issue usando o novo modelo JournalTableOfContents.
        
        Args:
            user: Usuário responsável pela operação
            section_list: Lista de dicionários com dados das seções
            collection: Coleção associada ao journal

        A ordem de section_list é registrada em sort_order. As seções da
        coleção que não estão em section_list são removidas, exceto as
        vinculadas a artigos.

        Raises:
            ValueError: se alguma seção não tem texto ou idioma; as seções
            válidas são gravadas, mas nenhuma é removida
        """
        if not section_list:
            return
            
        keep_ids = []
        invalid = []
        for sort_order, item in enumerate(section_list):
            section_title = item.get("t")
            language = item.get("l")
            if not section_title or not language:
                invalid.append(item)
                continue

            toc = TableOfContents.create_or_update(
                user=user,
                issue=self,
                collection=collection,
                language=language,
                title=section_title,
                code=item.get("c"),
            )
            if toc.sort_order != sort_order:
                toc.sort_order = sort_order
                toc.updated_by = user
                toc.save()
            keep_ids.append(toc.id)

        if invalid:
            raise ValueError(f"Sections without text or language: {invalid}")
        self.table_of_contents.filter(
            journal_toc__collection=collection,
            article__isnull=True,
        ).exclude(id__in=keep_ids).delete()

    def add_bibliographic_strips(self, user, bibliographic_strips_data):
        """
        Adiciona tiras bibliográficas ao Issue.
        
        Args:
            user: Usuário responsável pela operação
            bibliographic_strips_data: Lista de dicionários com dados das tiras
                                     Formato: [{"text": "text", "language": language_obj}, ...]
        """
        if not bibliographic_strips_data:
            return
            
        for item in bibliographic_strips_data:
            text = item.get("text")
            language = item.get("language")
            
            if not text or not language:
                continue
                
            BibliographicStrip.get_or_create(
                user=user,
                issue=self,
                language=language,
                text=text,
            )

    def add_issue_titles(self, user, issue_titles_data):
        """
        Adiciona títulos ao Issue.
        
        Args:
            user: Usuário responsável pela operação
            issue_titles_data: Lista de dicionários com dados dos títulos
                              Formato: [{"title": "title", "language": language_obj}, ...]
        """
        if not issue_titles_data:
            return
            
        for item in issue_titles_data:
            title = item.get("title")
            language = item.get("language")
            
            if not title or not language:
                continue
                
            IssueTitle.get_or_create(
                user=user,
                issue=self,
                language=language,
                title=title,
            )

    @property
    def total_articles(self):
        if self.article_set is None:
            return 0
        return self.article_set.count()

    def articlemeta_format(self, collection):
        # Evita importacao circular
        from .formats.articlemeta_format import get_articlemeta_format_issue
        return get_articlemeta_format_issue(self, collection)

    def save(self, *args, **kwargs):
        # Gerar campos computados se estiverem ausentes
        if not self.order:
            self.order = self.generate_order()
        if not self.issue_pid_suffix:
            self.issue_pid_suffix = self.generate_issue_pid_suffix()
        if not self.issue_folder:
            self.issue_folder = self.generate_issue_folder()
            
        super().save(*args, **kwargs)

    def generate_issue_pid_suffix(self):
        return str(self.generate_order()).zfill(4)

    def generate_order_supplement(self, suppl_start=1000):
        suppl_val = _get_digits(self.supplement)
        return suppl_start + suppl_val

    def generate_order_number(self, spe_start=2000):
        parts = self.number.split("spe")[-1]
        spe_val = _get_digits(parts)
        return spe_start + spe_val

    def generate_order(self, suppl_start=1000, spe_start=2000):
        if self.supplement is not None:
            return self.generate_order_supplement(suppl_start)

        if not self.number:
            return 1

        if "spe" in self.number:
            return self.generate_order_number(spe_start)
        if self.number == "ahead":
            return 9999

        number = _get_digits(self.number)
        return number or 1


class IssueTitle(CommonControlField):
    issue = ParentalKey(
        Issue,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="issue_title",
    )
    title = models.CharField(_("Issue Title"), max_length=255, blank=True, null=True)
    language = models.ForeignKey(
        Language, on_delete=models.CASCADE, blank=True, null=True
    )

    panels = [FieldPanel("title"), AutocompletePanel("language")]

    def __str__(self):
        return f"{self.title} ({self.language.code2 if self.language else 'no-lang'})"

    class Meta:
        verbose_name = _("Title")
        verbose_name_plural = _("Titles")
        unique_together = [("issue", "language")]
        indexes = [
            models.Index(
                fields=[
                    "issue", "language"
                ]
            )
        ]

    @property
    def data(self):
        return {
            "title": self.title,
            "language": self.language.code2 if self.language else None,
        }

    @classmethod
    def get(cls, issue, language):
        try:
            language = Language.get(language)
        except Language.DoesNotExist:
            raise cls.DoesNotExist(f"IssueTitle.get requires valid language for {language}")
        return cls.objects.get(issue=issue, language=language)
    
    @classmethod
    def create(cls, user, issue, language, title):
        try:
            language = Language.get(language)
        except Language.DoesNotExist:
            raise cls.DoesNotExist(f"IssueTitle.create requires valid language for {language}")
 
        try:
            obj = cls()
            obj.issue = issue
            obj.language = language
            obj.title = title
            obj.creator = user
            obj.save()
            return obj
        except IntegrityError:
            return cls.get(issue, language)

    @classmethod
    def get_or_create(cls, user, issue, language, title):
        try:
            return cls.get(issue, language)
        except cls.DoesNotExist:
            return cls.create(user, issue, language, title)   
        

class BibliographicStrip(CharFieldLangMixin, CommonControlField):
    issue = ParentalKey(
        Issue,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="bibliographic_strip",
    )
    class Meta:
        verbose_name = _("Bibliographic Strip")
        verbose_name_plural = _("Bibliographic Strips")
        unique_together = [("issue", "language")]
        indexes = [
            models.Index(
                fields=[
                    "issue", "language"
                ]
            )
        ]

    @property
    def data(self):
        return {
            "text": self.text,
            "language": self.language.code2 if self.language else None,
        }

    @classmethod
    def get(cls, issue, language):
        try:
            language = Language.get(language)
        except Language.DoesNotExist:
            raise cls.DoesNotExist(f"{cls}.get requires valid language for {language}")
        return cls.objects.get(issue=issue, language=language)
    
    @classmethod
    def create(cls, user, issue, language, text):
        try:
            language = Language.get(language)
        except Language.DoesNotExist:
            raise cls.DoesNotExist(f"{cls}.create requires valid language for {language}")
        try:
            obj = cls()
            obj.issue = issue
            obj.language = language
            obj.text = text
            obj.creator = user
            obj.save()
            return obj
        except IntegrityError:
            return cls.get(issue, language)

    @classmethod
    def get_or_create(cls, user, issue, language, text):
        try:
            return cls.get(issue, language)
        except cls.DoesNotExist:
            return cls.create(user, issue, language, text)        


class IssueExporter(BaseExporter):
    """
    Controla exportações de fascículos para o ArticleMeta
    """

    parent = ParentalKey(
        Issue,
        on_delete=models.CASCADE,
        related_name="exporter",
        verbose_name=_("Issue"),
    )


class TableOfContents(Orderable, CommonControlField):
    """
    Relacionamento ordenado entre Issue e JournalTableOfContents.
    Este modelo substitui os relacionamentos antigos sections e code_sections.
    """
    # use .sort_order field from Orderable base class para obter a ordem
    issue = ParentalKey(
        Issue,
        on_delete=models.CASCADE,
        related_name="table_of_contents",
        verbose_name=_("Issue"),
    )
    journal_toc = models.ForeignKey(
        JournalTableOfContents,
        on_delete=models.CASCADE,
        verbose_name=_("Table of Contents Section"),
    )
    
    panels = [
        AutocompletePanel("journal_toc"),
    ]
    
    class Meta:
        verbose_name = _("Table of Contents")
        verbose_name_plural = _("Table of Contents")
        unique_together = [("issue", "journal_toc")]
        ordering = ["sort_order"]
    
    def __str__(self):
        return f"{self.issue} - {self.journal_toc}"

    @classmethod
    def get_items_by_title(cls, issue, title):
        if not issue:
            raise ValueError("TableOfContents.get_items_by_title requires valid issue")
        if not title:
            raise ValueError("TableOfContents.get_items_by_title requires valid title")
        title = title.strip()
        if issue.table_of_contents is None:
            raise cls.DoesNotExist("TableOfContents.get_items_by_title requires valid issue")
        items = cls.objects.filter(issue=issue, journal_toc__text__iexact=title)
        if not items.exists():
            items = cls.objects.filter(cls.get_query_by_v49_title(issue, title), issue=issue)
        return items.order_by("sort_order")

    @staticmethod
    def get_query_by_v49_title(issue, title):
        """
        Entrada do v49 com texto em mais de um idioma, gravada por parte
        (ex.: "Artigos / Articles"): busca as partes pelo código da entrada
        """
        query = Q(pk__in=[])
        for am_issue in AMIssue.objects.filter(new_record=issue, data__issue__has_key="v49"):
            for item in am_issue.data["issue"]["v49"]:
                text = (item.get("t") or "").strip()
                if text.lower() == title.lower():
                    query |= Q(
                        journal_toc__collection=am_issue.collection,
                        journal_toc__code=item.get("c"),
                        journal_toc__text__in=[part.strip() for part in text.split("/")],
                    )
        return query
    
    @classmethod
    def get(cls, issue, journal_toc=None, collection=None, language=None, title=None, code=None):
        if not issue:
            raise cls.DoesNotExist("TableOfContents.get requires valid issue")
        if not journal_toc:
            journal_toc = JournalTableOfContents.get(
                issue.journal, collection, language, title, code
            )
        if not journal_toc:
            raise cls.DoesNotExist("TableOfContents.get requires valid journal_toc")
        return cls.objects.get(issue=issue, journal_toc=journal_toc)
    
    @classmethod
    def create(cls, user, issue, journal_toc=None, collection=None, language=None, title=None, code=None):
        try:
            if not user:
                raise cls.DoesNotExist("TableOfContents.get requires valid user")
            if not issue:
                raise cls.DoesNotExist("TableOfContents.get requires valid issue")
            if not journal_toc:
                journal_toc = JournalTableOfContents.create_or_update(
                    user,
                    issue.journal,
                    collection,
                    language,
                title,
                code,
            )
            obj = cls()
            obj.issue = issue
            obj.journal_toc = journal_toc
            obj.creator = user
            obj.save()
            return obj
        except IntegrityError:
            return cls.get(issue, journal_toc=journal_toc)

    @classmethod
    def create_or_update(cls, user, issue, collection, language, title, code):
        journal_toc = JournalTableOfContents.create_or_update(
            user,
            issue.journal,
            collection,
            language,
            title,
            code,
        )
        try:
            return cls.get(issue, journal_toc)
        except cls.DoesNotExist:
            return cls.create(user, issue, journal_toc)
