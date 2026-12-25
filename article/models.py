import logging
import os
import sys
import traceback
from datetime import datetime
from functools import cached_property

from django.conf import settings
from django.contrib.postgres.indexes import GinIndex
from django.core.files.base import ContentFile
from django.db import IntegrityError, models
from django.db.models import Q, Count, Min
from django.db.models.fields.json import KeyTransform
from django.db.utils import DataError
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django_prometheus.models import ExportModelOperationsMixin
from legendarium.formatter import descriptive_format
from modelcluster.fields import ParentalKey
from modelcluster.models import ClusterableModel
from packtools.sps.formats import crossref, pmc, pubmed
from packtools.sps.pid_provider.xml_sps_lib import XMLWithPre, generate_finger_print
from wagtail.admin.panels import FieldPanel, InlinePanel, ObjectList, TabbedInterface
from wagtail.models import Orderable
from wagtailautocomplete.edit_handlers import AutocompletePanel
from packtools.sps.libs.requester import NonRetryableError

from article import choices
from article.exceptions import (
    ArticlePidV2IssuePIDMismatchError,
    ArticlePidV2JournalNotFoundError,
)
from article.utils.url_builder import ArticleURLBuilder
from collection.models import Collection
from core.forms import CoreAdminModelForm
from core.models import CommonControlField  # Ajuste o import conforme sua estrutura
from core.models import (
    BaseExporter,
    BaseLegacyRecord,
    FlexibleDate,
    Language,
    License,
    LicenseStatement,
    TextLanguageMixin,
    CharFieldLangMixin,
)
from core.utils.utils import NonRetryableError, check_url_availability
from doi.models import DOI
from doi_manager.models import CrossRefConfiguration
from institution.models import Publisher, Sponsor
from issue.exceptions import IssueLegacyPIDNotFoundError
from issue.models import Issue, TableOfContents
from journal.models import Journal, SciELOJournal
from pid_provider import choices as pid_provider_choices
from pid_provider.models import PidProviderXML
from pid_provider.provider import PidProvider
from location.models import Location
from organization.models import Organization, NormAffiliation
from researcher.models import AffiliationMixin, CollabMixin, ResearchNameMixin
from tracker.models import BaseEvent, EventSaveError, UnexpectedEvent
from vocabulary.models import Keyword


class RequestXMLException(Exception):
    """Exceção personalizada para erros na requisição de XML"""
    pass

class XMLException(Exception):
    """Exceção personalizada para erros na requisição de XML"""
    pass

class UnableToRegisterPIDError(Exception):
    """Exceção personalizada para erros ao registrar PID"""
    pass

class AMArticle(BaseLegacyRecord):
    """
    Modelo que representa a coleta de dados de Issue na API Article Meta.

    from:
        https://articlemeta.scielo.org/api/v1/issue/?collection={collection}&code={code}"
    """

    pid = models.CharField(
        _("PID"),
        max_length=23,
        blank=True,
        null=True,
    )
    new_record = models.ForeignKey(
        "Article",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="legacy_article",
    )

    # collection e pid são definidos somente pelo sistema (importação do
    # ArticleMeta ou geração automática); campos read_only são excluídos
    # do form, então o usuário não os altera na criação nem na edição.
    panels_legacy_article = [
        AutocompletePanel("collection", read_only=True),
        FieldPanel("new_record"),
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
            ObjectList(panels_legacy_article, heading=_("Legacy article")),
            ObjectList(panels_articlemeta, heading=_("ArticleMeta")),
        ]
    )


    class Meta:
        verbose_name = _("Legacy article")
        verbose_name_plural = _("Legacy articles")
        indexes = [
            models.Index(
                fields=[
                    "pid",
                ]
            ),
        ]


class Article(
    ExportModelOperationsMixin("article"), CommonControlField, ClusterableModel
):
    pp_xml = models.ForeignKey(
        PidProviderXML,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    data_status = models.CharField(
        _("Data status"),
        max_length=15,
        null=True,
        blank=True,
        choices=choices.DATA_STATUS,
        default=choices.DATA_STATUS_UNDEF,
    )
    pid_v2 = models.CharField(_("PID V2"), max_length=23, null=True, blank=True)
    pid_v3 = models.CharField(
        _("PID V3"), max_length=23, null=True, blank=True, unique=True
    )
    sps_pkg_name = models.CharField(
        _("Package name"), max_length=64, null=True, blank=True
    )
    journal = models.ForeignKey(
        Journal,
        verbose_name=_("Journal"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    doi = models.ManyToManyField(DOI, blank=True)
    pub_date_day = models.CharField(
        _("pub date day"),
        max_length=10,
        null=True,
        blank=True,
        help_text=_("Dia de publicação no site."),
    )
    pub_date_month = models.CharField(
        _("pub date month"),
        max_length=10,
        null=True,
        blank=True,
        help_text=_("Mês de publicação no site."),
    )
    pub_date_year = models.CharField(
        max_length=4, null=True, blank=True, help_text=_("Ano de publicação no site.")
    )
    fundings = models.ManyToManyField(
        "ArticleFunding", verbose_name=_("Fundings"), blank=True
    )
    languages = models.ManyToManyField(Language, blank=True)
    titles = models.ManyToManyField("DocumentTitle", blank=True)
    # researchers field replaced by contrib_persons (ContribPerson model)
    # researchers = models.ManyToManyField(Researcher, blank=True)
    article_type = models.CharField(max_length=50, null=True, blank=True)
    # abstracts = models.ManyToManyField("DocumentAbstract", blank=True)
    sections = models.ManyToManyField(TableOfContents, blank=True)
    license_statements = models.ManyToManyField(LicenseStatement, blank=True)
    license = models.ForeignKey(
        License, on_delete=models.SET_NULL, null=True, blank=True
    )
    issue = models.ForeignKey(Issue, on_delete=models.SET_NULL, null=True, blank=True)
    first_page = models.CharField(max_length=20, null=True, blank=True)
    last_page = models.CharField(max_length=20, null=True, blank=True)
    elocation_id = models.CharField(max_length=64, null=True, blank=True)
    keywords = models.ManyToManyField(Keyword, blank=True)
    valid = models.BooleanField(default=False, blank=True, null=True)
    errors = models.JSONField(default=None, blank=True, null=True)
    is_public = models.BooleanField(default=False, blank=True, null=True)
    is_classic_public = models.BooleanField(default=False, blank=True, null=True)
    is_new_public = models.BooleanField(default=False, blank=True, null=True)
    data_availability_status = models.CharField(
        _("Data Availability Status"),
        max_length=30,
        null=True,
        blank=True,
        choices=choices.DATA_AVAILABILITY_STATUS,
        default=choices.DATA_AVAILABILITY_STATUS_NOT_PROCESSED,
    )

    invalid_data_availability_status = models.CharField(
        _("Invalid data availability status from XML"),
        max_length=255,
        null=True,
        blank=True,
        help_text=_("Armazena valores inválidos recebidos do XML")
    )

    peer_review_stats = models.JSONField(
        _("Peer review statistics"),
        default=dict,
        blank=True,
        help_text=_("Todas as datas e intervalos do processo de revisão por pares"),
    )
    preprint_dateiso = models.CharField(
        _("Preprint Date (ISO)"),
        max_length=10,
        null=True,
        blank=True,
        help_text=_("Preprint publication date in ISO format (YYYY-MM-DD)")
    )
    received_dateiso = models.CharField(
        _("Received Date (ISO)"),
        max_length=10,
        null=True,
        blank=True,
        help_text=_("Date the article was received, in ISO format (YYYY-MM-DD)")
    )
    accepted_dateiso = models.CharField(
        _("Accepted Date (ISO)"),
        max_length=10,
        null=True,
        blank=True,
        help_text=_("Date the article was accepted, in ISO format (YYYY-MM-DD)")
    )
    days_preprint_to_received = models.IntegerField(null=True, blank=True)
    days_received_to_accepted = models.IntegerField(null=True, blank=True)
    days_accepted_to_published = models.IntegerField(null=True, blank=True)
    days_preprint_to_published = models.IntegerField(null=True, blank=True)
    days_receive_to_published = models.IntegerField(null=True, blank=True)
    days_preprint_to_received_estimated = models.BooleanField(null=True, blank=True)
    days_received_to_accepted_estimated = models.BooleanField(null=True, blank=True)
    days_accepted_to_published_estimated = models.BooleanField(null=True, blank=True)
    days_preprint_to_published_estimated = models.BooleanField(null=True, blank=True)
    days_receive_to_published_estimated = models.BooleanField(null=True, blank=True)

    base_form_class = CoreAdminModelForm

    # Metadados principais do artigo
    panels_identification = [
        FieldPanel("pid_v2", read_only=True),
        FieldPanel("pid_v3", read_only=True),
        AutocompletePanel("doi", read_only=True),
        FieldPanel("article_type", read_only=True),
        AutocompletePanel("sections", read_only=True),
        AutocompletePanel("titles", read_only=True),
    ]

    # Informações de publicação
    panels_publication = [
        AutocompletePanel("journal", read_only=True),
        AutocompletePanel("issue", read_only=True),
        FieldPanel("pub_date_year", read_only=True),
        FieldPanel("pub_date_month", read_only=True),
        FieldPanel("pub_date_day", read_only=True),
        FieldPanel("first_page", read_only=True),
        FieldPanel("last_page", read_only=True),
        FieldPanel("elocation_id", read_only=True),
    ]

    panels_open_science = [
        InlinePanel("related_articles", label=_("Related Articles")),
        AutocompletePanel("license", read_only=True),
        FieldPanel("data_availability_status", read_only=True),
        InlinePanel(
            "data_availability_statements", label=_("Data Availability Statements")
        ),
    ]
    # Conteúdo e classificação
    panels_content = [
        AutocompletePanel("languages", read_only=True),
        InlinePanel("abstracts", label=_("Abstract")),
        AutocompletePanel("keywords", read_only=True),
    ]

    # Autoria e colaboração
    panels_authorship = [
        InlinePanel("contrib_persons", label=_("Contributors")),
        InlinePanel("contrib_collabs", label=_("Collaborations")),
    ]

    # Licenciamento e financiamento
    panels_rights_funding = [
        AutocompletePanel("fundings", read_only=True),
    ]
    panels_processing = [
        FieldPanel("is_public", read_only=True),
        FieldPanel("is_classic_public", read_only=True),
        FieldPanel("is_new_public", read_only=True),
        FieldPanel("data_status", read_only=True),
        FieldPanel("valid", read_only=True),
    ]
    panels_errors = [
        FieldPanel("errors", read_only=True),
        InlinePanel("events", label=_("Events")),
    ]

    edit_handler = TabbedInterface(
        [
            ObjectList(panels_identification, heading=_("Identification")),
            ObjectList(panels_publication, heading=_("Publication Details")),
            ObjectList(panels_content, heading=_("Content & Classification")),
            ObjectList(panels_authorship, heading=_("Authors & Collaborators")),
            ObjectList(panels_open_science, heading=_("Open Science")),
            ObjectList(panels_rights_funding, heading=_("Funding")),
            ObjectList(panels_errors, heading=_("Errors")),
            ObjectList(panels_processing, heading=_("Processing")),
        ]
    )

    class Meta:
        ordering = ["-updated", "-created", "sps_pkg_name"]
        indexes = [
            models.Index(
                fields=[
                    "id",
                ]
            ),
            models.Index(
                fields=[
                    "valid",
                ]
            ),
            models.Index(
                fields=[
                    "data_status",
                ]
            ),
            models.Index(
                fields=[
                    "sps_pkg_name",
                ]
            ),
            models.Index(
                fields=[
                    "pid_v3",
                ]
            ),
            models.Index(
                fields=[
                    "pub_date_year",
                ]
            ),
            models.Index(fields=["pid_v2"]),
            models.Index(fields=["is_classic_public"]),
            models.Index(fields=["is_new_public"]),
            models.Index(fields=["pp_xml"]),
            models.Index(fields=["data_availability_status"]),
            models.Index(fields=["article_type"]),
            models.Index(fields=["days_preprint_to_received"]),
            models.Index(fields=["days_received_to_accepted"]),
            models.Index(fields=["days_accepted_to_published"]),
            models.Index(fields=["days_preprint_to_published"]),
            models.Index(fields=["days_receive_to_published"]),
            models.Index(fields=["days_receive_to_published_estimated"]),
            # filtro por errors__failed_attributes__contains (admin e recarga)
            GinIndex(
                KeyTransform("failed_attributes", "errors"),
                name="article_failed_attributes_gin",
            ),
        ]

    def __unicode__(self):
        return self.sps_pkg_name or self.pid_v3 or f"{self.doi.first()}" or self.title

    def __str__(self):
        return self.sps_pkg_name or self.pid_v3 or f"{self.doi.first()}" or self.title

    def failed_attributes(self):
        return ", ".join((self.errors or {}).get("failed_attributes") or [])

    failed_attributes.short_description = _("Attributes with load errors")

    @cached_property
    def xml_with_pre(self):
        try:
            return self.pp_xml.xml_with_pre
        except AttributeError:
            return PidProviderXML.get_xml_with_pre(self.pid_v3)

    @property
    def xmltree(self):
        try:
            return self.xml_with_pre.xmltree
        except AttributeError:
            return PidProvider.get_xmltree(self.pid_v3)

    def create_or_update_article_visual_counts(self, user, xmltree=None, errors=None):
        """
        Calcula/Recalcula fig, table-wrap, fórmulas e graphics a partir do XML do artigo.
        """
        # Evita importação circular.
        from article.sources.xmlsps import create_or_update_article_counts

        if errors is None:
            errors = []
        if xmltree is None:
            pp_xml = self.pp_xml
            if not pp_xml:
                raise ValueError(f"Article {self.pk} has no associated XML")
            xml_with_pre = pp_xml.xml_with_pre
            if not xml_with_pre:
                raise ValueError(
                    f"Unable to get XML to count visual elements from {pp_xml}"
                )
            xmltree = xml_with_pre.xmltree
        create_or_update_article_counts(xmltree, self, user, errors)
        return errors

    @cached_property
    def collections(self):
        """
        Returns the collections associated with this article.

        First tries to get collections from legacy_article relationships,
        then falls back to journal relationships if no legacy articles exist.

        Returns:
            list: List of Collection objects
        """
        if self.legacy_article.exists():
            return [
                item.collection
                for item in self.legacy_article.select_related("collection").all()
            ]

        if self.journal:
            return [
                item.collection
                for item in self.journal.scielojournal_set.select_related(
                    "collection"
                ).all()
            ]

        return []

    @classmethod
    def last_created_date(cls):
        try:
            last_created = cls.objects.filter(
                pid_v3__isnull=False,
            ).latest("created")
            return last_created.created
        except (AttributeError, cls.DoesNotExist):
            return datetime(1, 1, 1)

    @property
    def data(self):
        _data = {
            "article__pid_v2": self.pid_v2,
            "article__pid_v3": self.pid_v3,
        }
        return _data

    @property
    def source(self):
        """
        Return the format: Acta Cirúrgica Brasileira, Volume: 37, Issue: 7, Article number: e370704, Published: 10 OCT 2022
        """
        if not self.journal:
            return ""
        if not self.issue:
            return ""

        leg_dict = {
            "title": self.journal.title,
            "pubdate": self.issue.year,
            "volume": self.issue.volume,
            "number": self.issue.number,
            "suppl": self.issue.supplement,
            "fpage": self.first_page,
            "lpage": self.last_page,
            "elocation": self.elocation_id,
        }

        try:
            return descriptive_format(**leg_dict)
        except Exception as ex:
            return str(leg_dict)

    @property
    def pub_date(self):
        year = self.pub_date_year or ""
        month = self.pub_date_month or ""
        day = self.pub_date_day or ""

        if year and month and day:
            return f"{year}-{month.zfill(2)}-{day.zfill(2)}"

        elif year and month:
            return f"{year}-{month.zfill(2)}"

        else:
            return year

    @classmethod
    def get_by_pid_v3_or_by_sps_pkg_name(
        cls,
        pid_v3=None,
        sps_pkg_name=None,
    ):
        if not pid_v3 and not sps_pkg_name:
            raise ValueError("Article requires params: pid_v3 or sps_pkg_name")
        q = Q()
        if pid_v3:
            q |= Q(pid_v3=pid_v3)
        if sps_pkg_name:
            q |= Q(sps_pkg_name=sps_pkg_name)
        return cls.objects.filter(q).order_by("-updated").distinct()

    @classmethod
    def get(
        cls,
        pid_v3=None,
        sps_pkg_name=None,
        handle_multiple=False,
    ):
        if not pid_v3 and not sps_pkg_name:
            raise ValueError("Article requires params: pid_v3 or sps_pkg_name")
        try:
            return cls.objects.get(sps_pkg_name=sps_pkg_name, pid_v3=pid_v3)
        except cls.DoesNotExist:
            pass
        except cls.MultipleObjectsReturned:
            pass
        except Exception as e:
            raise e

        items = cls.get_by_pid_v3_or_by_sps_pkg_name(
            pid_v3=pid_v3,
            sps_pkg_name=sps_pkg_name,
        )
        if not items.exists():
            raise cls.DoesNotExist(
                "Article not found for pid_v3: {pid_v3} or sps_pkg_name: {sps_pkg_name}"
            )

        public = items.filter(is_classic_public=True)
        public_items = list(public)
        if len(public_items) == 1:
            return public_items[0]

        items = list(items)
        if len(public_items) == 0 and len(items) == 1:
            return items[0]

        if handle_multiple:
            return public_items[0] or items[0]

        raise cls.MultipleObjectsReturned(
            f"Multiple Article found for pid_v3: {pid_v3} or sps_pkg_name: {sps_pkg_name}"
        )

    @classmethod
    def create(
        cls,
        user,
        pid_v3=None,
        sps_pkg_name=None,
        handle_multiple=True,
    ):
        try:
            obj = cls()
            obj.pid_v3 = pid_v3
            obj.sps_pkg_name = sps_pkg_name
            obj.creator = user
            obj.save()
            return obj
        except IntegrityError:
            return cls.get(
                pid_v3=pid_v3,
                sps_pkg_name=sps_pkg_name,
                handle_multiple=handle_multiple,
            )

    @classmethod
    def create_or_update(
        cls,
        user,
        pid_v3=None,
        sps_pkg_name=None,
        handle_multiple=False,
    ):
        try:
            return cls.get(
                pid_v3=pid_v3,
                sps_pkg_name=sps_pkg_name,
                handle_multiple=handle_multiple,
            )
        except cls.DoesNotExist:
            return cls.create(user=user, pid_v3=pid_v3, sps_pkg_name=sps_pkg_name)

    @classmethod
    def get_or_create(
        cls,
        pid_v3=None,
        user=None,
        sps_pkg_name=None,
    ):
        return cls.create_or_update(user=user, pid_v3=pid_v3, sps_pkg_name=sps_pkg_name)

    def mark_as_completed(self, user=None):
        self.valid = True
        self.data_status = choices.DATA_STATUS_COMPLETED
        self.save()  # Salvar estado final
        self.pp_xml.mark_as_done()

    def set_date_pub(self, dates, save=True):
        if dates:
            self.pub_date_day = dates.get("day")
            self.pub_date_month = dates.get("month")
            self.pub_date_year = dates.get("year")
            if save:
                self.save()

    def set_pids(self, pids, save=True):
        self.pid_v2 = pids.get("v2")
        self.pid_v3 = pids.get("v3")
        if save:
            self.save()

    def is_indexed_at(self, db_acronym):
        return bool(self.journal) and self.journal.is_indexed_at(db_acronym)

    def create_legacy_keys(self, user=None, force_update=False):
        """
        Cria AMArticle (collection, pid_v2) para as coleções do artigo, isto
        é, as coleções do periódico cujo issn_scielo é o do pid_v2.

        Exige o AMIssue (PID do fascículo) do Issue em cada uma dessas
        coleções. Para coleções platform_status="new" (Issue não existe no
        ArticleMeta), o AMIssue que falta é gerado (Issue.create_legacy_keys).
        Valida todas as coleções antes de criar: em caso de erro nada é criado.

        Raises:
            ArticlePidV2JournalNotFoundError: issn do pid_v2 não corresponde a
                nenhum SciELOJournal do periódico
            IssueLegacyPIDNotFoundError: falta AMIssue em coleções do artigo
            ArticlePidV2IssuePIDMismatchError: pid_v2 não é do fascículo
        """
        if not self.pid_v2:
            # este valor deve vir pela importação do AM ou
            # pelo upload (migração ou alimentação direta)
            # via solicitação de pid para o pid provider
            return
        if not self.journal or not self.issue:
            raise ValueError(f"{self} requires journal and issue to create legacy keys")

        collections = [
            sj.collection
            for sj in self.journal.scielojournal_set.select_related("collection")
            .filter(issn_scielo=self.pid_v2[1:10])
            .exclude(collection__isnull=True)
        ]
        if not collections:
            raise ArticlePidV2JournalNotFoundError(self)

        if not force_update:
            done = set(
                self.legacy_article.filter(
                    pid=self.pid_v2, collection__in=collections
                ).values_list("collection_id", flat=True)
            )
            if done == {c.id for c in collections}:
                return

        am_issues = self._get_am_issues(user, collections)

        missing = [c.acron3 for c in collections if c.id not in am_issues]
        if missing:
            raise IssueLegacyPIDNotFoundError(self.issue, missing)

        issue_pid = self.pid_v2[1:18]
        mismatches = [
            {"collection": c.acron3, "issue_pid": am_issues[c.id].pid}
            for c in collections
            if am_issues[c.id].pid != issue_pid
        ]
        if mismatches:
            raise ArticlePidV2IssuePIDMismatchError(self, mismatches)

        for collection in collections:
            am_issue = am_issues[collection.id]
            try:
                am_article = AMArticle.get(self.pid_v2, collection)
            except AMArticle.DoesNotExist:
                # AMArticle gerado no core herda as flags do fascículo
                # (fascículo criado no core não existe no ArticleMeta e é
                # exportado); flags de registro existente não são alteradas
                am_article = AMArticle.create(
                    self.pid_v2,
                    collection,
                    user=user,
                    status="done",
                    allow_import_from_am=am_issue.allow_import_from_am,
                    allow_export_to_am=am_issue.allow_export_to_am,
                )
            self.legacy_article.add(am_article)

    def _get_am_issues(self, user, collections):
        """
        Retorna {collection_id: AMIssue} do Issue nas coleções informadas,
        gerando os que faltam nas coleções platform_status="new".
        """
        am_issues = {
            item.collection_id: item
            for item in self.issue.legacy_issue.filter(collection__in=collections)
        }
        if any(
            c.platform_status == "new" and c.id not in am_issues for c in collections
        ):
            self.issue.create_legacy_keys(user, platform_status_list=("new",))
            am_issues = {
                item.collection_id: item
                for item in self.issue.legacy_issue.filter(collection__in=collections)
            }
        return am_issues

    def get_legacy_keys(self, collection_acron_list=None, is_active=None, allow_export_to_am=None):
        """
        Raises:
            LegacyKeysNotFoundError, LegacyKeysExportNotAllowedError
            (ver BaseLegacyRecord.select_legacy_keys)
        """
        return AMArticle.select_legacy_keys(
            self,
            self.legacy_article,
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
    def select_items(
        cls,
        collection_acron_list=None,
        journal_acron_list=None,
        from_pub_year=None,
        until_pub_year=None,
        volume=None,
        number=None,
        supplement=None,
        from_updated_date=None,
        until_updated_date=None,
        data_status_list=None,
        valid=None,
        pp_xml__isnull=None,
        sps_pkg_name__isnull=None,
        article_license__isnull=None,
        params=None,
    ):
        params = params or {}
        if collection_acron_list:
            params["journal__scielojournal__collection__acron3__in"] = (
                collection_acron_list
            )
        if journal_acron_list:
            params["journal__scielojournal__journal_acron__in"] = journal_acron_list

        if from_pub_year:
            params["issue__year__gte"] = from_pub_year
        if until_pub_year:
            params["issue__year__lte"] = until_pub_year

        if from_updated_date:
            params["updated_date__gte"] = from_updated_date
        if until_updated_date:
            params["updated_date__lte"] = until_updated_date

        if data_status_list:
            params["data_status__in"] = data_status_list

        if volume:
            params["issue__volume"] = volume
        if number:
            params["issue__number"] = number
        if supplement:
            params["issue__supplement"] = supplement

        q = Q()
        if valid is not None:
            q |= Q(valid=valid)
        if pp_xml__isnull is not None:
            q |= Q(pp_xml__isnull=pp_xml__isnull)
        if sps_pkg_name__isnull is not None:
            q |= Q(sps_pkg_name__isnull=sps_pkg_name__isnull)
        if article_license__isnull is not None:
            q |= Q(article_license__isnull=article_license__isnull)
        return cls.objects.filter(q, **params).distinct()

    @classmethod
    def select_journal_articles(cls, journal=None, journal_id=None, issns=None):
        if not issns and not journal and not journal_id:
            raise ValueError(
                "Article.select_journal_articles requires issns, journal or journal_id param"
            )
        if journal:
            return cls.objects.filter(journal=journal)
        if journal_id:
            return cls.objects.filter(journal_id=journal_id)
        return cls.objects.filter(
            Q(journal__official__issn_print__in=issns)
            | Q(journal__official__issn_electronic__in=issns)
        )

    @cached_property
    def langs(self):
        return [lang.code2 for lang in self.languages.all()]

    @property
    def urls_data(self):
        return self.get_urls_data()

    def get_urls_data(self, collection=None):
        """
        URLs (classic e new) do artigo nas coleções do periódico. Com
        collection, monta somente as URLs desta coleção (evita consultar
        legacy_article das demais).
        """
        urls = []
        scielo_journals = self.journal.scielojournal_set.select_related("collection")
        if collection:
            scielo_journals = scielo_journals.filter(collection=collection)
        for sj in scielo_journals:
            try:
                pid_v2 = (
                    self.legacy_article.filter(collection=sj.collection).first().pid
                )
            except AttributeError:
                pid_v2 = None
            if not pid_v2:
                continue
            url_builder = ArticleURLBuilder(
                sj.collection.base_url,
                sj.journal_acron,
                pid_v2,
                self.pid_v3,
            )
            for item in url_builder.get_urls(self.langs):
                item["collection"] = sj.collection
                urls.append(item)
        return urls

    def get_availability(
        self, collection_acron_list=None, collection=None, fmt=None, params=None
    ):
        params = params or {}
        if fmt:
            params["fmt"] = fmt
        if collection:
            params["collection"] = collection
        if collection_acron_list:
            params["collection__acron3__in"] = collection_acron_list
        return self.article_availability.filter(available=True, **params)

    def check_availability(
        self,
        user,
        force_update=False,
        timeout=None,
        published_collection_ids=None,
        collection=None,
    ):
        """
        published_collection_ids: coleções em que a coleta em andamento já
        comprova que o documento está publicado (ex.: o OPAC acabou de listá-lo
        como público). As URLs dessas coleções não são consultadas; as demais,
        sim. Não usar dados gravados de coletas anteriores: a fonte do XML e a
        publicação podem ter mudado desde então.

        collection: limita a verificação às URLs desta coleção (as URLs das
        demais coleções não são consultadas nem removidas). Sem collection,
        verifica todas as coleções do artigo.
        """
        try:
            if not self.is_pp_xml_valid():
                return False

            if (
                not force_update
                and self.is_available(collection=collection)
                and not self.is_availability_outdated(collection=collection)
            ):
                return self.mark_as_available()

            urls = [
                item.url
                for item in self.article_availability.all()
                if not collection or item.collection_id == collection.id
            ]

            published_collection_ids = set(published_collection_ids or ())
            for item in self.get_urls_data(collection=collection):
                if collection and item["collection"].id != collection.id:
                    continue
                if item["url"] in urls:
                    urls.remove(item["url"])
                ArticleAvailability.create_or_update(
                    user,
                    self,
                    collection=item["collection"],
                    url=item["url"],
                    fmt=item["format"],
                    lang=item.get("lang"),
                    timeout=timeout,
                    published_by_source=(
                        item["collection"].id in published_collection_ids
                    ),
                )
            if urls:
                self.article_availability.filter(url__in=urls).delete()
            return self.mark_as_available()
        except Exception as e:
            exc_type, exc_value, exc_traceback = sys.exc_info()
            UnexpectedEvent.create(
                action="article.models.Article.check_availability",
                item=str(self),
                exception=e,
                exc_traceback=exc_traceback,
                detail={
                    "collection": collection and collection.acron3,
                    "traceback": traceback.format_exc(),
                },
            )

    def is_availability_outdated(self, collection=None):
        """
        Indica se os registros de disponibilidade (da coleção, se informada)
        precisam ser reconsultados:
        o PidProviderXML foi atualizado depois da verificação mais antiga
        (XML novo/alterado ou dados de registro alterados; XML idêntico não
        regrava o PidProviderXML, ver PidProviderXML.is_updated).
        Sem registros, está desatualizado.

        No pipeline, load_article grava o PidProviderXML (mark_as_done) antes
        de check_availability, portanto a verificação feita em seguida fica
        mais recente que PidProviderXML.updated.
        """
        records = self.article_availability.all()
        if collection:
            records = records.filter(collection=collection)
        oldest_check = records.aggregate(oldest=Min("updated"))["oldest"]
        if not oldest_check:
            return True

        pp_xml_updated = self.pp_xml and self.pp_xml.updated
        if pp_xml_updated and pp_xml_updated > oldest_check:
            return True
        return False

    def mark_as_available(self):
        save = False
        public = self.classic_available().exists()
        if self.is_classic_public != public:
            self.is_classic_public = public
            save = True
        public = self.new_available().exists()
        if self.is_new_public != public:
            self.is_new_public = public
            save = True
        if self.is_classic_public or self.is_new_public:
            if self.data_status != choices.DATA_STATUS_PUBLIC:
                self.data_status = choices.DATA_STATUS_PUBLIC
                save = True
            if not self.is_public:
                self.is_public = True
                save = True
        if save:
            self.save()
        return bool(self.is_public)

    def is_available(self, collection_acron_list=None, fmt=None, collection=None):
        return self.get_availability(
            fmt=fmt, collection_acron_list=collection_acron_list, collection=collection
        ).exists()

    def new_available(self, collection_acron_list=None):
        return self.get_availability(
            fmt="xml", collection_acron_list=collection_acron_list
        )

    def classic_available(self, collection_acron_list=None):
        params = {"url__contains": "/scielo.php"}
        return self.get_availability(
            fmt="html", collection_acron_list=collection_acron_list, params=params
        )

    def get_text_langs(self, collection_acron_list=None, fmt=None):
        by_collection = {}
        params = {}
        if fmt:
            params["fmt"] = fmt
        else:
            params["fmt__in"] = ["html", "pdf"]
        if collection_acron_list:
            params["collection__acron3__in"] = collection_acron_list
        for item in self.article_availability.filter(lang__isnull=False, **params).select_related('collection', 'lang').distinct():
            acron3 = item.collection.acron3
            code2 = item.lang.code2
            fmt = item.fmt
            by_collection.setdefault(acron3, {})
            by_collection[acron3].setdefault(fmt, [])
            if code2 not in by_collection[acron3][fmt]:
                by_collection[acron3][fmt].append(code2)
        return by_collection

    def add_event(self, user, name):
        return ArticleEvent.create(user, self, name)

    def add_related_article(self, user, href, ext_link_type, related_type, related_article=None):
        return RelatedArticle.create_or_update(
            user,
            self,
            href,
            ext_link_type,
            related_type,
            related_article=related_article,
        )

    @classmethod
    def mark_items_as_public(
        cls, journal=None, journal_id=None, force_update=False, user=None
    ):
        # DATA_STATUS_DELETED, DATA_STATUS_MOVED, DATA_STATUS_INVALID, DATA_STATUS_DUPLICATED,
        if force_update:
            exclusion_list = []
        else:
            exclusion_list = choices.DATA_STATUS_EXCLUSION_LIST + [
                choices.DATA_STATUS_PUBLIC
            ]
        for item in (
            cls.select_journal_articles(journal=journal, journal_id=journal_id)
            .exclude(
                data_status__in=exclusion_list,
            )
            .iterator()
        ):
            item.check_availability(user)

    @classmethod
    def mark_items_as_invalid(cls, journal=None, journal_id=None):
        qs = cls.select_journal_articles(journal=journal, journal_id=journal_id)
        if qs.count() == 0:
            return
        for item in qs.iterator():
            item.is_pp_xml_valid()

    def is_pp_xml_valid(self):
        if not self.pp_xml:
            try:
                self.pp_xml = PidProviderXML.get_by_pid_v3(pid_v3=self.pid_v3)
            except PidProviderXML.DoesNotExist:
                self.pp_xml = None

        if not self.pp_xml or not self.pp_xml.xml_with_pre:
            if self.data_status != choices.DATA_STATUS_INVALID:
                self.data_status = choices.DATA_STATUS_INVALID
                self.save()
            return None
        return self.id

    @classmethod
    def find_duplicated_pkg_names(cls, journal=None, journal_id=None):
        # Busca em ambos os campos de ISSN
        params = {}
        if journal:
            params["journal"] = journal
        if journal_id:
            params["journal__id"] = journal_id
        return (
            cls.objects.filter(**params)
            .exclude(sps_pkg_name__isnull=True)
            .exclude(sps_pkg_name="")
            .exclude(data_status=choices.DATA_STATUS_DUPLICATED)
            .values("sps_pkg_name")
            .annotate(count=Count("id"))
            .filter(count__gt=1)
            .values_list("sps_pkg_name", flat=True)
        )
    
    @classmethod
    def find_duplicated_pid_v2(cls, journal=None, journal_id=None):
        # Busca em ambos os campos de ISSN
        params = {}
        if journal:
            params["journal"] = journal
        if journal_id:
            params["journal__id"] = journal_id
        return (
            cls.objects.filter(**params)
            .exclude(pid_v2__isnull=True)
            .exclude(pid_v2="")
            .exclude(data_status=choices.DATA_STATUS_DUPLICATED)
            .values("pid_v2")
            .annotate(count=Count("id"))
            .filter(count__gt=1)
            .values_list("pid_v2", flat=True)
        )

    @classmethod
    def deduplicate_items(cls, user, journal=None, journal_id=None, mark_as_duplicated=False, deduplicate=False):
        """
        Corrige todos os artigos marcados como DATA_STATUS_DUPLICATED com base nos ISSNs fornecidos.

        Args:
            issns: Lista de ISSNs para verificar duplicatas.
            user: Usuário que está executando a operação.
        """
        article_duplicated_pid_v2 = cls.find_duplicated_pid_v2(
            journal, journal_id
        )
        if article_duplicated_pid_v2.exists():
            if mark_as_duplicated:
                cls.objects.filter(pid_v2__in=article_duplicated_pid_v2).exclude(
                    data_status=choices.DATA_STATUS_DUPLICATED
                ).update(
                    data_status=choices.DATA_STATUS_DUPLICATED,
                )
            if deduplicate:
                for pid_v2 in article_duplicated_pid_v2:
                    cls.fix_duplicated_items(user, None, pid_v2)

        article_duplicated_pkg_names = cls.find_duplicated_pkg_names(
            journal, journal_id
        )
        if article_duplicated_pkg_names.exists():
            if mark_as_duplicated:
                cls.objects.filter(sps_pkg_name__in=article_duplicated_pkg_names).exclude(
                    data_status=choices.DATA_STATUS_DUPLICATED
                ).update(
                    data_status=choices.DATA_STATUS_DUPLICATED,
                )
            if deduplicate:
                for pkg_name in article_duplicated_pkg_names:
                    cls.fix_duplicated_items(user, pkg_name, None)
        return article_duplicated_pkg_names

    @classmethod
    def fix_duplicated_items(cls, user, pkg_name, pid_v2):
        """
        Corrige artigos marcados como DATA_STATUS_DUPLICATED com base no pkg_name fornecido.

        Args:
            pkg_name: Nome do pacote para verificar duplicatas.
            user: Usuário que está executando a operação.

        Returns:
            int: Número de artigos atualizados.
        """
        try:
            filters = Q()
            if pkg_name:
                filters |= Q(sps_pkg_name=pkg_name)
            if pid_v2:
                filters |= Q(pid_v2=pid_v2)
            articles = cls.objects.filter(filters).exclude(
                data_status=choices.DATA_STATUS_DUPLICATED
            )
            if articles.count() <= 1:
                return articles.first()

            # Mantém o artigo mais recente como o correto
            not_available_articles = []
            for item in articles.order_by("-updated"):
                if item.check_availability(user):
                    return item
                else:
                    not_available_articles.append(item)

            not_available_articles[0].data_status = choices.DATA_STATUS_DEDUPLICATED
            not_available_articles[0].save()
            return not_available_articles[0]

        except Exception as exception:
            exc_type, exc_value, exc_traceback = sys.exc_info()
            UnexpectedEvent.create(
                exception=exception,
                exc_traceback=exc_traceback,
                action="article.models.Article.fix_duplicated_items",
                detail=pkg_name or pid_v2,
            )

    @property
    def license_url(self):
        try:
            return self.license.url
        except (AttributeError, TypeError):
            pass
        try:
            url = self.license_statements.first().url
            if url:
                return url
        except (AttributeError, TypeError):
            pass
        return None


class DataAvailabilityStatement(CharFieldLangMixin, CommonControlField):
    article = ParentalKey(
        Article,
        on_delete=models.CASCADE,
        related_name="data_availability_statements",
    )

    base_form_class = CoreAdminModelForm

    @classmethod
    def create_or_update(cls, user, article, language, text):
        try:
            obj = cls.get(article=article, language=language)
            obj.updated_by = user
            obj.text = text
            obj.save()
            return obj
        except cls.DoesNotExist:
            return cls.create(user, article, language, text)


    @classmethod
    def get(
        cls,
        article,
        language,
    ):
        if article and language:
            if not isinstance(language, Language):
                language = Language.get(code2=language)
            try:
                return cls.objects.get(article=article, language=language)
            except cls.MultipleObjectsReturned:
                return cls.objects.filter(article=article, language=language).first()
        raise ValueError("DataAvailabilityStatement.get requires article parameter")

    @classmethod
    def create(
        cls,
        user,
        article,
        language,
        text,
    ):
        try:
            if not isinstance(language, Language):
                language = Language.get(code2=language)
            obj = cls()
            obj.creator = user
            obj.text = text
            obj.article = article
            obj.language = language
            obj.save()
            return obj
        except IntegrityError:
            return cls.get(article=article, language=language)


class ArticleFunding(CommonControlField):
    award_id = models.CharField(_("Award ID"), blank=True, null=True, max_length=100)
    funding_source = models.ForeignKey(
        Sponsor, null=True, blank=True, on_delete=models.SET_NULL
    )

    autocomplete_search_field = "award_id"

    def autocomplete_label(self):
        return str(self)

    class Meta:
        indexes = [
            models.Index(
                fields=[
                    "award_id",
                ]
            ),
            models.Index(
                fields=[
                    "funding_source",
                ]
            ),
        ]

    panels = [
        FieldPanel("award_id"),
        AutocompletePanel("funding_source"),
    ]

    base_form_class = CoreAdminModelForm

    def __unicode__(self):
        return "%s | %s" % (self.award_id, self.funding_source)

    def __str__(self):
        return "%s | %s" % (self.award_id, self.funding_source)

    @property
    def data(self):
        _data = {
            "article_funding__award_id": self.award_id,
        }
        if self.funding_source:
            _data.update(self.funding_source.data)

        return _data

    @classmethod
    def get_or_create(cls, award_id, funding_source, user):
        if not award_id or not funding_source:
            raise ValueError(
                "ArticleFunding.get_or_create requires award_id and funding_source"
            )
        try:
            return cls.objects.get(award_id=award_id, funding_source=funding_source)
        except cls.DoesNotExist:
            try:
                article_funding = cls()
                article_funding.award_id = award_id
                article_funding.funding_source = funding_source
                article_funding.creator = user
                article_funding.save()
                return article_funding
            except Exception as e:
                exc_type, exc_value, exc_traceback = sys.exc_info()
                UnexpectedEvent.create(
                    exception=e,
                    exc_traceback=exc_traceback,
                    detail=dict(
                        function="article.models.ArticleFunding.get_or_create",
                        award_id=award_id,
                    ),
                )


class DocumentTitle(TextLanguageMixin, CommonControlField):
    ...

    autocomplete_search_field = "plain_text"

    def autocomplete_label(self):
        return str(self)

    def __str__(self):
        return f"{self.plain_text} - {self.language}"

    @classmethod
    def get(
        cls,
        title,
    ):
        if title:
            try:
                return cls.objects.get(plain_text=title)
            except cls.MultipleObjectsReturned:
                return cls.objects.first(plain_text=title)
        raise ValueError("DocumentTitle requires title parameter")

    @classmethod
    def create_or_update(cls, title, rich_text, language, user):
        try:
            obj = cls.get(title=title)
            obj.updated_by = user
        except cls.DoesNotExist:
            obj = cls()
            obj.plain_text = title
            obj.creator = user

        obj.language = language or obj.language
        obj.rich_text = rich_text or obj.rich_text
        obj.save()
        return obj


class DocumentAbstract(TextLanguageMixin, CommonControlField, Orderable):
    article = ParentalKey(
        Article,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="abstracts",
    )

    panels = [
        AutocompletePanel("language"),
        FieldPanel("plain_text"),
    ]
    base_form_class = CoreAdminModelForm

    class Meta:
        unique_together = [
            ("article", "language"),
        ]
        indexes = [
            models.Index(
                fields=[
                    "language",
                ]
            ),
        ]

    def __str__(self):
        return f"[{self.language}] {self.plain_text}"

    @classmethod
    def get(
        cls,
        article,
        language,
    ):
        if article:
            try:
                return cls.objects.get(article=article, language=language)
            except cls.MultipleObjectsReturned:
                return cls.objects.filter(article=article, language=language).first()
        raise ValueError("DocumentAbstract.get requires article parameter")

    @classmethod
    def create(
        cls,
        user,
        article,
        language,
        text,
        rich_text=None,
    ):
        try:
            obj = cls()
            obj.creator = user
            obj.plain_text = text or obj.plain_text
            obj.rich_text = rich_text or obj.rich_text
            obj.article = article or obj.article
            obj.language = language or obj.language
            obj.save()
            return obj
        except IntegrityError:
            return cls.get(article=article, language=language)

    @classmethod
    def create_or_update(
        cls,
        user,
        article,
        language,
        text,
        rich_text,
    ):
        try:
            obj = cls.get(article=article, language=language)
            obj.plain_text = text or obj.plain_text
            obj.article = article or obj.article
            obj.rich_text = rich_text or obj.rich_text
            obj.language = language or obj.language
            obj.updated_by = user
            obj.save()
            return obj
        except cls.DoesNotExist:
            return cls.create(user, article, language, text, rich_text)


class ArticleEventType(CommonControlField):
    code = models.CharField(_("Code"), blank=True, null=True, max_length=20)

    class Meta:
        indexes = [
            models.Index(
                fields=[
                    "code",
                ]
            ),
        ]

    def __unicode__(self):
        return "%s" % self.code

    def __str__(self):
        return "%s" % self.code

    @property
    def data(self):
        return dict(article_event_type__code=self.code)

    @classmethod
    def get_or_create(cls, code, user):
        try:
            return cls.objects.get(code=code)
        except cls.DoesNotExist:
            article_event_type = cls()
            article_event_type.code = code
            article_event_type.creator = user
            article_event_type.save()

            return article_event_type


class ArticleHistory(CommonControlField):
    event_type = models.ForeignKey(
        ArticleEventType, null=True, blank=True, on_delete=models.SET_NULL
    )
    date = models.ForeignKey(
        FlexibleDate, null=True, blank=True, on_delete=models.SET_NULL
    )

    panels = [
        AutocompletePanel("event_type"),
        AutocompletePanel("date"),
    ]

    class Meta:
        indexes = [
            models.Index(
                fields=[
                    "event_type",
                ]
            ),
            models.Index(
                fields=[
                    "date",
                ]
            ),
        ]

    def __unicode__(self):
        return "%s (%s)" % (self.code, self.date)

    def __str__(self):
        return "%s (%s)" % (self.code, self.date)

    @property
    def data(self):
        return dict(
            article_history__event_type=self.event_type,
            article_history__date=self.date.data,
        )


class ArticleCountType(models.Model):
    TYPE_FIG = "fig"
    TYPE_DISP_FORMULA = "disp-formula"
    TYPE_TABLE_WRAP = "table-wrap"
    TYPE_GRAPHIC = "graphic"
    TYPE_INLINE_GRAPHIC = "inline-graphic"
    TYPE_INLINE_FORMULA = "inline-formula"
    VISUAL_TYPES = (
        TYPE_FIG,
        TYPE_DISP_FORMULA,
        TYPE_TABLE_WRAP,
        TYPE_GRAPHIC,
        TYPE_INLINE_GRAPHIC,
        TYPE_INLINE_FORMULA,
    )

    code = models.CharField(_("Code"), blank=True, null=True, max_length=20, unique=True)

    class Meta:
        indexes = [
            models.Index(
                fields=[
                    "code",
                ]
            ),
        ]

    def __unicode__(self):
        return "%s" % self.code

    def __str__(self):
        return "%s" % self.code

class ArticleCount(models.Model):
    article = models.ForeignKey(
        Article,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="counts",
    )
    count_type = models.ForeignKey(
        ArticleCountType, null=True, blank=True, on_delete=models.SET_NULL
    )
    count = models.IntegerField(_("Count"), null=True, blank=True)
    language = models.ForeignKey(
        Language,
        on_delete=models.SET_NULL,
        verbose_name=_("Language"),
        null=True,
        blank=True,
    )

    panels = [
        FieldPanel("article", read_only=True),
        FieldPanel("count_type", read_only=True),
        FieldPanel("count", read_only=True),
        FieldPanel("language", read_only=True),
    ]

    class Meta:
        unique_together = [("article", "count_type", "language")]
        indexes = [
            models.Index(
                fields=[
                    "article",
                ]
            ),
            models.Index(
                fields=[
                    "count_type",
                ]
            ),
            models.Index(
                fields=[
                    "language",
                ]
            ),
        ]

    def __unicode__(self):
        return f"{self.article} | {self.count_type} | {self.count} | {self.language}"

    def __str__(self):
        return f"{self.article} | {self.count_type} | {self.count} | {self.language}"

    @property
    def data(self):
        return dict(
            article_count__count_type=self.count_type,
            article_count__count=self.count,
            article_count__language=self.language,
        )


def article_directory_path(instance, filename):
    try:
        return os.path.join(
            *instance.article.sps_pkg_name.split("-"), instance.format_name, filename
        )
    except AttributeError:
        return os.path.join(instance.article.pid_v3, instance.format_name, filename)


class ArticleFormat(CommonControlField):

    article = ParentalKey(
        Article,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="format",
    )
    format_name = models.CharField(
        _("Article Format"), max_length=20, null=True, blank=True
    )
    version = models.PositiveIntegerField(null=True, blank=True)
    file = models.FileField(
        null=True,
        blank=True,
        verbose_name=_("File"),
        upload_to=article_directory_path,
    )
    report = models.JSONField(null=True, blank=True)
    valid = models.BooleanField(default=None, null=True, blank=True)
    finger_print = models.CharField(max_length=64, null=True, blank=True)

    base_form_class = CoreAdminModelForm
    panels = [
        FieldPanel("file"),
        FieldPanel("format_name"),
        FieldPanel("version"),
        FieldPanel("report"),
    ]

    class Meta:
        verbose_name = _("Article Format")
        verbose_name_plural = _("Article Formats")
        unique_together = [("article", "format_name", "version")]
        indexes = [
            models.Index(
                fields=[
                    "article",
                ]
            ),
            models.Index(
                fields=[
                    "format_name",
                ]
            ),
            models.Index(
                fields=[
                    "version",
                ]
            ),
        ]

    def __unicode__(self):
        return f"{self.article} {self.format_name} {self.created.isoformat()}"

    def __str__(self):
        return f"{self.article} {self.format_name} {self.created.isoformat()}"

    @classmethod
    def get(cls, article, format_name=None, version=None):
        if article and format_name and version:
            try:
                return cls.objects.get(
                    article=article, format_name=format_name, version=version
                )
            except cls.MultipleObjectsReturned:
                return cls.objects.filter(
                    article=article, format_name=format_name, version=version
                ).last()
        raise ValueError(
            "ArticleFormat.get requires article and format_name and version"
        )

    @classmethod
    def create(cls, user, article, format_name=None, version=None):
        if article or format_name or version:
            try:
                obj = cls()
                obj.article = article
                obj.format_name = format_name
                obj.version = version
                obj.creator = user
                obj.save()
                return obj
            except IntegrityError:
                return cls.get(article, format_name, version)
        raise ValueError(
            "ArticleFormat.create requires article and format_name and version"
        )

    @classmethod
    def create_or_update(cls, user, article, format_name=None, version=None):
        try:
            obj = cls.get(article, format_name=format_name, version=version)
            obj.updated_by = user
            obj.format_name = format_name or obj.format_name
            obj.version = version or obj.version
            obj.save()
        except cls.DoesNotExist:
            obj = cls.create(user, article, format_name, version)
        return obj

    def save_file(self, filename, content):
        finger_print = generate_finger_print(content)
        if finger_print != self.finger_print:
            try:
                self.file.delete()
            except Exception as e:
                pass
            self.file.save(filename, ContentFile(content))
            self.finger_print = finger_print
            self.save()

    @classmethod
    def generate(
        cls,
        user,
        article,
        format_name,
        filename,
        function_generate_format,
        indexed_check=False,
        data=None,
        version=None,
    ):
        if indexed_check and not article.is_indexed_at(format_name):
            return
        try:
            version = version or 1
            obj = None
            obj = cls.create_or_update(user, article, format_name, version)
            xmltree = article.xmltree
            if data is not None:
                content = function_generate_format(xmltree, data=data)
            else:
                content = function_generate_format(xmltree)
            obj.save_file(filename, content)
            obj.report = None
            obj.save()
            return obj
        except Exception as e:
            exc_type, exc_value, exc_traceback = sys.exc_info()
            unexpected_event = UnexpectedEvent.create(
                exception=e,
                exc_traceback=exc_traceback,
                detail=dict(
                    function="article.models.ArticleFormat.generate",
                    format_name=format_name,
                    article_pid_v3=article.pid_v3,
                    sps_pkg_name=article.sps_pkg_name,
                ),
            )
            if obj:
                obj.report = unexpected_event.data
                obj.valid = False
                obj.save()

    @classmethod
    def generate_formats(cls, user, article):
        for doi in article.doi.all():
            if not doi.value:
                break
            try:
                prefix = doi.value.split("/")[0]
                crossref_data = CrossRefConfiguration.get_data(prefix)
                cls.generate(
                    user,
                    article,
                    "crossref",
                    article.sps_pkg_name + ".xml",
                    crossref.pipeline_crossref,
                    data=crossref_data,
                )
            except CrossRefConfiguration.DoesNotExist:
                break
        cls.generate(
            user,
            article,
            "pubmed",
            article.sps_pkg_name + ".xml",
            pubmed.pipeline_pubmed,
            indexed_check=False,
        )
        cls.generate(
            user,
            article,
            "pmc",
            article.sps_pkg_name + ".xml",
            pmc.pipeline_pmc,
            indexed_check=False,
        )


def article_source_path(instance, filename):
    """Define o caminho para upload de arquivos de fonte de artigos"""
    subdir = "/".join(instance.sps_pkg_name.split("-"))
    return f"article_sources/{subdir}/{filename}"


class ArticleSource(CommonControlField):
    """
    Represent article sources with URL or file
    Fields:
        created
        updated
        url
        file
        source_date
        status
    """

    class StatusChoices(models.TextChoices):
        PENDING = "pending", _("Pending")
        PROCESSING = "processing", _("Processing")
        COMPLETED = "completed", _("Completed")
        ERROR = "error", _("Error")
        REPROCESS = "reprocess", _("Reprocess")
        URL_ERROR = "url_error", _("URL Error")
        XML_ERROR = "xml_error", _("XML Error")
        NOT_PUBLIC = "not_public", _("Not public")

    url = models.URLField(
        verbose_name=_("Article URL"),
        max_length=200,
        blank=True,
        null=True,
        help_text=_("Article URL"),
    )
    file = models.FileField(
        verbose_name=_("Article file"),
        upload_to=article_source_path,
        null=True,
        blank=True,
        help_text=_("Upload article file"),
    )
    source_date = models.CharField(
        verbose_name=_("Source date"),
        # data (YYYY-MM-DD) ou data e hora completas (ISO 8601),
        # ex.: updated do OPAC "2026-10-28T02:42:17"
        max_length=32,
        null=True,
        blank=True,
        help_text=_("Date of data collection or original data date"),
    )
    status = models.CharField(
        verbose_name=_("Status"),
        max_length=20,
        choices=StatusChoices.choices,
        default=StatusChoices.PENDING,
        help_text=_("Processing status of the article source"),
    )
    pid_provider_xml = models.ForeignKey(
        PidProviderXML,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        verbose_name=_("PID Provider XML"),
        help_text=_("Related PID Provider XML instance"),
    )
    detail = models.JSONField(null=True, blank=True, default=None)
    pid = models.CharField(max_length=24, null=True, blank=True)
    collection = models.ForeignKey(
        Collection,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        verbose_name=_("Collection"),
        help_text=_("Related Collection instance"),
    )
            
    base_form_class = CoreAdminModelForm

    panels = [
        FieldPanel("url", read_only=True),
        FieldPanel("file", read_only=True),
        FieldPanel("source_date", read_only=True),
        FieldPanel("status"),
        FieldPanel("collection", read_only=True),
        FieldPanel("pid", read_only=True),
        FieldPanel("pid_provider_xml", read_only=True),
        FieldPanel("detail", read_only=True),
    ]

    @staticmethod
    def autocomplete_custom_queryset_filter(search_term, request=None):
        return ArticleSource.objects.filter(
            Q(url__icontains=search_term) | Q(file__icontains=search_term)
        )

    def autocomplete_label(self):
        if self.url:
            return f"{self.url}"
        elif self.file:
            return f"{self.file.name}"
        return f"ArticleSource #{self.pk}"

    class Meta:
        verbose_name = _("Article Source")
        verbose_name_plural = _("Article Sources")
        indexes = [
            models.Index(fields=["url"]),
            models.Index(fields=["source_date"]),
            models.Index(fields=["status"]),
            models.Index(fields=["status", "updated"]),
            models.Index(fields=["pid_provider_xml"]),
        ]

    def __unicode__(self):
        if self.url:
            return f"{self.url}"
        elif self.file:
            return f"{self.file.name}"
        return f"ArticleSource #{self.pk}"

    def __str__(self):
        if self.url:
            return f"{self.url}"
        elif self.file:
            return f"{self.file.name}"
        return f"ArticleSource #{self.pk}"

    @classmethod
    def get(cls, url):
        if url:
            try:
                return cls.objects.get(url__iexact=url)
            except cls.MultipleObjectsReturned:
                return cls.objects.filter(url__iexact=url).first()

        raise ValueError("ArticleSource.get requires url")

    # document["source_type"] dos documentos do OPACHarvester
    SOURCE_TYPE_OPAC = "opac"

    @classmethod
    def create(cls, user, url=None, source_date=None, collection=None, pid=None, is_public=None, detail=None):
        if not url:
            raise ValueError("ArticleSource.create requires url")

        try:
            obj = cls()
            obj.creator = user
            obj.url = url
            obj.source_date = source_date
            obj.collection = collection
            obj.pid = pid
            obj.detail = detail
            if is_public is False:
                obj.status = cls.StatusChoices.NOT_PUBLIC
            else:
                obj.status = cls.StatusChoices.PENDING
            obj.save()
            return obj
        except IntegrityError:
            return cls.get(url=url)

    @classmethod
    def create_or_update(
        cls, user, url=None, source_date=None, collection=None, pid=None, force_update=None, auto_solve_pid_conflict=False,
        is_public=None, detail=None, timeout=None,
    ):
        try:
            obj = cls.get(url=url)
            changed = obj.update(
                source_date,
                collection,
                pid,
                is_public,
            )
        except cls.DoesNotExist:
            obj = cls.create(
                user,
                url=url,
                source_date=source_date,
                collection=collection,
                pid=pid,
                is_public=is_public,
                detail=detail,
            )
            changed = True
        add_pid_provider_changed = obj.add_pid_provider(
            user, force_update, auto_solve_pid_conflict, timeout=timeout
        )
        if changed or add_pid_provider_changed:
            obj.updated_by = user
            obj.save()
        return obj
    
    def update(
        self, 
        source_date,
        collection,
        pid,
        is_public,
    ):
        changed = False
        if self.source_date != source_date:
            self.source_date = source_date
            changed = True
        if self.collection != collection:
            self.collection = collection
            changed = True
        if self.pid != pid:
            self.pid = pid
            changed = True
        if is_public is False and self.status != ArticleSource.StatusChoices.NOT_PUBLIC:
            self.status = ArticleSource.StatusChoices.NOT_PUBLIC
            changed = True
        elif (
            is_public is True
            and self.status == ArticleSource.StatusChoices.NOT_PUBLIC
        ):
            self.status = ArticleSource.StatusChoices.PENDING
            changed = True
        return changed

    def get_pid_provider_xml_id(self):
        try:
            return self.pid_provider_xml.id
        except AttributeError:
            pass

    @cached_property
    def xml_with_pre(self):
        if self.pid_provider_xml:
            try:
                return self.pid_provider_xml.xml_with_pre
            except AttributeError:
                pass
        if self.file and self.file.path and os.path.isfile(self.file.path):
            try:
                return list(XMLWithPre.create(path=self.file.path))[0]
            except Exception as e:
                pass
        if self.url:
            try:
                return list(XMLWithPre.create(uri=self.url))[0]
            except Exception as e:
                pass

    @cached_property
    def sps_pkg_name(self):
        try:
            return self.xml_with_pre.sps_pkg_name
        except Exception:
            pass

    def request_xml(self, timeout=None):
        if not self.url:
            raise ValueError("URL is required")

        # sem timeout informado, vale o padrão do packtools
        kwargs = {"timeout": timeout} if timeout else {}
        try:
            xml_with_pre = list(XMLWithPre.create(uri=self.url, **kwargs))[0]
            self.save_file(
                f"{xml_with_pre.sps_pkg_name}.xml", xml_with_pre.tostring(pretty_print=True)
            )
        except NonRetryableError as e:
            raise RequestXMLException(
                f"Non-retryable error while requesting XML: {e}"
            ) from e
        except Exception as e:
            raise XMLException(
                f"Error while requesting XML: {e}"
            ) from e

    def save_file(self, filename, content):
        try:
            self.file.delete(save=False)
        except Exception as e:
            pass
        self.file.save(filename, ContentFile(content))

    # Métodos para controle de status
    def mark_as_processing(self):
        """Marca como processando"""
        self.status = self.StatusChoices.PROCESSING
        self.save()

    def mark_as_completed(self):
        """Marca como concluído"""
        self.status = self.StatusChoices.COMPLETED

    def mark_as_error(self):
        """Marca como erro"""
        self.status = self.StatusChoices.ERROR

    def mark_as_url_error(self):
        """Marca como erro de URL"""
        self.status = self.StatusChoices.URL_ERROR

    def mark_as_xml_error(self):
        """Marca como erro de XML"""
        self.status = self.StatusChoices.XML_ERROR

    def mark_for_reprocess(self):
        """Marca para reprocessamento"""
        self.status = self.StatusChoices.REPROCESS
        self.save()

    # Métodos de consulta por status
    @classmethod
    def get_pending(cls):
        """Retorna fontes pendentes"""
        return cls.objects.filter(status=cls.StatusChoices.PENDING)

    @classmethod
    def get_for_reprocess(cls):
        """Retorna fontes marcadas para reprocessamento"""
        return cls.objects.filter(status=cls.StatusChoices.REPROCESS)

    @classmethod
    def get_processing(cls):
        """Retorna fontes em processamento"""
        return cls.objects.filter(status=cls.StatusChoices.PROCESSING)

    @classmethod
    def get_completed(cls):
        """Retorna fontes concluídas"""
        return cls.objects.filter(status=cls.StatusChoices.COMPLETED)

    @classmethod
    def get_with_errors(cls):
        """Retorna fontes com erro"""
        return cls.objects.filter(status=cls.StatusChoices.ERROR)

    @classmethod
    def get_needs_processing(cls):
        """Retorna fontes que precisam ser processadas (pending + reprocess)"""
        return cls.objects.filter(
            status__in=[cls.StatusChoices.PENDING, cls.StatusChoices.REPROCESS]
        )

    def add_pid_provider(
        self, user, force_update=False, auto_solve_pid_conflict=False, timeout=None
    ):
        """
        Executa o pipeline de obtenção de XML e registro de PID para este
        ArticleSource. Evita refazer etapas já concluídas, a menos que
        ``force_update=True``.

        Etapas:
            1. request_xml  — baixa o XML da URL e salva em ``self.file``
               • Pula se ``self.file`` já existe em disco E ``force_update`` é False
            2. request_pid  — registra o XML no PidProvider e associa ``self.pid_provider_xml``
               • Pula se ``self.pid_provider_xml`` já está associado E ``force_update`` é False

        Se uma etapa anterior falhou (ex: tem arquivo mas não tem
        pid_provider_xml), somente a etapa faltante é executada.
        """
        try:
            changed = False
            try:
                if self.status == ArticleSource.StatusChoices.NOT_PUBLIC:
                    if not force_update:
                        return changed

                if force_update or not self.file or not os.path.isfile(self.file.path):
                    # faz download do xml
                    self.request_xml(timeout=timeout)
                    changed = True

                if force_update or not self.pid_provider_xml:
                    # atribui pid_provider_xml
                    self.request_pid(
                        user, force_update, auto_solve_pid_conflict, 
                    )
                    changed = True

                if changed:
                    self.mark_as_completed()
            except XMLException as e:
                self.mark_as_xml_error()
                raise
            except RequestXMLException as e:
                self.mark_as_url_error()
                raise
            except Exception as e:
                self.mark_as_error()
                raise
        except Exception as e:
            exc_type, exc_value, exc_traceback = sys.exc_info()
            self.detail = self.detail or {}
            self.detail.update({
                "error_type": str(type(e)),
                "error_msg": str(e),
                "traceback": traceback.format_exc()
            })
            changed = True
        return changed

    def request_pid(self, user, force_update, auto_solve_pid_conflict):
        # Instancia o provedor de PIDs
        pp = PidProvider()

        # Solicita PID para o arquivo XML/ZIP
        responses = pp.provide_pid_for_xml_zip(
            self.file.path,
            user,
            filename=self.sps_pkg_name,
            # PidProviderXML.origin_date guarda somente a data (YYYY-MM-DD)
            origin_date=self.source_date and self.source_date[:10],
            force_update=force_update,
            is_published=True,
            auto_solve_pid_conflict=auto_solve_pid_conflict,
            collection_acron=self.collection and self.collection.acron3,
        )

        # Obtém a primeira resposta (assumindo apenas uma)
        response = list(responses)[0]
        v3 = response.get("v3")
        if v3:
            # Associa o PidProviderXML ao ArticleSource
            self.pid_provider_xml = PidProviderXML.get_by_pid_v3(v3)
            if not self.pid_provider_xml:
                raise UnableToRegisterPIDError(f"Unable to get by pid v3: {v3}")
        else:
            raise UnableToRegisterPIDError(response)


class ArticleAvailability(CommonControlField):
    collection = models.ForeignKey(
        Collection,
        verbose_name=_("Collection"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    lang = models.ForeignKey(
        Language,
        verbose_name=_("Language"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    article = ParentalKey(
        Article,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="article_availability",
    )
    url = models.URLField(max_length=500, unique=True)
    available = models.BooleanField(default=False)
    fmt = models.CharField(_("Format"), max_length=4, null=True, blank=True)
    error = models.CharField(max_length=40, null=True, blank=True)

    panels = [
        FieldPanel("url", read_only=True),
        FieldPanel("collection", read_only=True),
        FieldPanel("available", read_only=True),
        FieldPanel("fmt", read_only=True),
        FieldPanel("error", read_only=True),
    ]

    class Meta:
        indexes = [
            models.Index(fields=["article", "available"]),
            models.Index(fields=["article", "collection", "fmt"]),
        ]
        # url já tem unique=True (cria índice automaticamente)

    @classmethod
    def get(cls, url):
        return cls.objects.get(url=url)

    @classmethod
    def create(
        cls,
        user,
        article,
        collection,
        url,
        fmt,
        lang,
        timeout=None,
        published_by_source=False,
    ):
        try:
            obj = cls(
                article=article,
                collection=collection,
                url=url,
                fmt=fmt,
                lang=lang,
                creator=user,
            )
            if published_by_source:
                obj.mark_as_published_by_source()
            else:
                obj.check_availability(timeout)
            obj.save()
            return obj
        except IntegrityError:
            return cls.get(url)

    @classmethod
    def create_or_update(
        cls,
        user,
        article,
        collection,
        url,
        fmt,
        lang,
        timeout=None,
        published_by_source=False,
    ):
        try:
            if lang:
                lang = Language.objects.filter(code2=lang).first()
            obj = cls.get(url=url)
            obj.fmt = fmt
            obj.lang = lang
            obj.collection = collection
            obj.update(user, timeout, published_by_source=published_by_source)
            return obj
        except cls.DoesNotExist:
            return cls.create(
                user=user,
                article=article,
                collection=collection,
                url=url,
                fmt=fmt,
                lang=lang,
                timeout=timeout,
                published_by_source=published_by_source,
            )

    def mark_as_published_by_source(self):
        """
        A coleta em andamento (OPAC) comprova que o documento está publicado
        nesta coleção: registra como disponível sem consultar a URL
        (substitui check_availability).
        """
        if not self.available or self.error:
            self.available = True
            self.error = None
            self.updated = timezone.now()
        return self.available

    def check_availability(self, timeout=None):
        if not self.collection.is_active:
            self.available = False
            self.error = "CollectionInactive"
            self.updated = timezone.now()
            return self.available
        if self.collection.platform_status == "classic":
            if "scielo.php" not in self.url:
                self.available = False
                self.error = "PlatformMismatch"
                self.updated = timezone.now()
                return self.available
        try:
            available = check_url(self.url, timeout)
            error = None
        except Exception as e:
            available = False
            error = str(type(e).__name__)
        if available != self.available or error != self.error:
            self.available = available
            self.error = error
            self.updated = timezone.now()
        return available

    def update(self, user, timeout=None, published_by_source=False):
        if published_by_source:
            self.mark_as_published_by_source()
        else:
            self.check_availability(timeout)
        self.updated_by = user
        self.save()

    @property
    def data(self):
        return {
            "format": self.fmt,
            "lang": self.lang and self.lang.code2,
            "url": self.url,
            "available": self.available,
            "last_checked": self.updated.isoformat() if self.updated else None,
        }

    @classmethod
    def get_stats(cls, article, **filters):
        """
        Retorna relatório com total, total indisponível e dados dos itens indisponíveis.

        Args:
            article: Instância do Article ou ID do artigo (opcional)
            **filters: Filtros adicionais do Django ORM

        Returns:
            dict: Relatório de indisponibilidade com dados completos
        """
        # Construir queryset base
        queryset = cls.objects.filter(article=article, **filters)

        # Contar totais
        total = queryset.count()
        unavailable_queryset = queryset.filter(available=False)
        total_unavailable = unavailable_queryset.count()

        # Obter dados completos dos itens indisponíveis
        unavailable_items = []
        for item in queryset.filter(available=False):
            unavailable_items.append(item.data)

        return {
            "total": total,
            "total_available": total - total_unavailable,
            "availability_rate": (
                round(((total - total_unavailable) / total * 100), 2)
                if total > 0
                else 0
            ),
            "unavailable_items": unavailable_items,
        }


def check_url(url, timeout=None):
    return check_url_availability(
        url,
        timeout=timeout or 30,
        attempts=getattr(settings, "ARTICLE_AVAILABILITY_CHECK_ATTEMPTS", 2),
    )


class ArticleAffiliation(AffiliationMixin, CommonControlField):
    """
    Represents an affiliation associated with an article.
    
    Inherits from AffiliationMixin (which provides raw organization fields and
    organization FK) and CommonControlField (for audit fields).
    """
    article = ParentalKey(
        Article,
        on_delete=models.CASCADE,
        related_name="affiliations",
        verbose_name=_("Article"),
    )
    
    # Raw level fields for organization division
    raw_level_1 = models.CharField(
        _("Raw Level 1"),
        max_length=255,
        null=True,
        blank=True,
        help_text=_("Raw first level of organization division"),
    )
    raw_level_2 = models.CharField(
        _("Raw Level 2"),
        max_length=255,
        null=True,
        blank=True,
        help_text=_("Raw second level of organization division"),
    )
    raw_level_3 = models.CharField(
        _("Raw Level 3"),
        max_length=255,
        null=True,
        blank=True,
        help_text=_("Raw third level of organization division"),
    )
    
    # Normalized affiliation reference
    normalized = models.ForeignKey(
        NormAffiliation,
        verbose_name=_("Normalized Affiliation"),
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        help_text=_("Reference to normalized affiliation data"),
    )

    panels = [
        AutocompletePanel("article"),
        AutocompletePanel("organization"),
        FieldPanel("raw_text"),
        FieldPanel("raw_institution_name"),
        FieldPanel("raw_country_name"),
        FieldPanel("raw_country_code"),
        FieldPanel("raw_state_name"),
        FieldPanel("raw_state_acron"),
        FieldPanel("raw_city_name"),
        FieldPanel("raw_level_1"),
        FieldPanel("raw_level_2"),
        FieldPanel("raw_level_3"),
        AutocompletePanel("normalized"),
    ]

    base_form_class = CoreAdminModelForm

    class Meta:
        indexes = [
            models.Index(fields=["article"]),
            models.Index(fields=["organization"]),
            models.Index(fields=["normalized"]),
            models.Index(fields=["article", "organization"]),
        ]

    def autocomplete_label(self):
        if self.organization:
            return f"{self.article} - {self.organization}"
        if self.raw_institution_name:
            return f"{self.article} - {self.raw_institution_name}"
        if self.raw_text:
            return f"{self.article} - {self.raw_text}"
        return f"{self.article} - Affiliation"

    @staticmethod
    def autocomplete_custom_queryset_filter(search_term, request=None):
        return ArticleAffiliation.objects.filter(
            Q(raw_text__icontains=search_term)
            | Q(raw_institution_name__icontains=search_term)
            | Q(raw_country_name__icontains=search_term)
            | Q(raw_state_name__icontains=search_term)
            | Q(raw_city_name__icontains=search_term)
        )

    def __str__(self):
        if self.organization:
            return f"{self.article} - {self.organization}"
        elif self.raw_institution_name:
            return f"{self.article} - {self.raw_institution_name}"
        elif self.raw_text:
            return f"{self.article} - {self.raw_text}"
        return f"{self.article} - Affiliation"

    @classmethod
    def get(cls, article, organization=None, **kwargs):
        """
        Get an article affiliation by article and organization or other parameters.
        
        Args:
            article: Article instance
            organization: Organization instance (optional)
            **kwargs: Additional filter parameters including raw_level_1, raw_level_2, 
                     raw_level_3, normalized, and any raw organization fields
            
        Returns:
            ArticleAffiliation instance
            
        Raises:
            ValueError: If article is not provided
            cls.DoesNotExist: If no matching instance found
        """
        if not article:
            raise ValueError("ArticleAffiliation.get requires article parameter")
        
        params = {"article": article}
        if organization:
            params["organization"] = organization
        params.update(kwargs)
        
        try:
            return cls.objects.get(**params)
        except cls.MultipleObjectsReturned:
            return cls.objects.filter(**params).first()

    @classmethod
    def create(cls, user, article, organization=None, **kwargs):
        """
        Create a new article affiliation.
        
        Args:
            user: User creating the instance
            article: Article instance
            organization: Organization instance (optional)
            **kwargs: Additional field values including raw fields and level fields
            
        Returns:
            New ArticleAffiliation instance
        """
        if not article:
            raise ValueError("ArticleAffiliation.create requires article parameter")
        
        obj = cls()
        obj.article = article
        if organization:
            obj.organization = organization
        
        # Set raw organization fields if provided (using parent class constant)
        for field in cls.RAW_ORGANIZATION_FIELDS:
            if field in kwargs:
                setattr(obj, field, kwargs[field])
        
        # Set raw level fields if provided
        for field in ['raw_level_1', 'raw_level_2', 'raw_level_3']:
            if field in kwargs:
                setattr(obj, field, kwargs[field])
        
        # Set normalized field if provided
        if 'normalized' in kwargs:
            obj.normalized = kwargs['normalized']
        
        if user:
            obj.creator = user
        
        obj.save()
        return obj

    @classmethod
    def create_or_update(cls, user, article, organization=None, **kwargs):
        """
        Create a new article affiliation or update an existing one.
        
        Lookup strategy (in priority order):
        1. If organization is provided, lookup by article + organization
        2. Otherwise, lookup by article + raw_text if provided
        3. Otherwise, lookup by article + raw_institution_name if provided
        
        Args:
            user: User creating/updating the instance
            article: Article instance
            organization: Organization instance (optional, used for lookup)
            **kwargs: Additional field values including level fields
            
        Returns:
            ArticleAffiliation instance (created or updated)
        """
        if not article:
            raise ValueError("ArticleAffiliation.create_or_update requires article parameter")
        
        try:
            # Build lookup parameters
            lookup_params = {"article": article}
            if organization:
                lookup_params["organization"] = organization
            elif 'raw_text' in kwargs and kwargs['raw_text']:
                lookup_params["raw_text"] = kwargs['raw_text']
            elif 'raw_institution_name' in kwargs and kwargs['raw_institution_name']:
                lookup_params["raw_institution_name"] = kwargs['raw_institution_name']
            
            obj = cls.get(**lookup_params)
            
            # Update fields
            if organization:
                obj.organization = organization
            
            # Update raw organization fields (using parent class constant)
            for field in cls.RAW_ORGANIZATION_FIELDS:
                if field in kwargs:
                    setattr(obj, field, kwargs[field])
            
            # Update raw level fields
            for field in ['raw_level_1', 'raw_level_2', 'raw_level_3']:
                if field in kwargs:
                    setattr(obj, field, kwargs[field])
            
            # Update normalized field
            if 'normalized' in kwargs:
                obj.normalized = kwargs['normalized']
            
            if user:
                obj.updated_by = user
            
            obj.save()
            return obj
            
        except cls.DoesNotExist:
            return cls.create(user=user, article=article, organization=organization, **kwargs)

    def set_normalized(self, user, organization=None, location=None, level_1=None, level_2=None, level_3=None):
        """
        Set the normalized affiliation for this article affiliation.
        
        This method creates or retrieves a NormAffiliation instance and links it to
        this ArticleAffiliation.
        
        Args:
            user: User performing the operation
            organization: Organization instance (optional)
            location: Location instance (optional)
            level_1: First level of division (optional)
            level_2: Second level of division (optional)
            level_3: Third level of division (optional)
            
        Returns:
            The updated ArticleAffiliation instance
        """
        norm_aff = NormAffiliation.create_or_update(
            user=user,
            organization=organization,
            location=location,
            level_1=level_1,
            level_2=level_2,
            level_3=level_3,
        )
        self.normalized = norm_aff
        self.updated_by = user
        self.save()
        return self

    def update_normalized(self, user, **kwargs):
        """
        Update the normalized affiliation linked to this article affiliation.
        
        If no normalized affiliation exists, creates one. If updating would violate
        the unique_together constraint, reuses an existing matching NormAffiliation.
        
        Args:
            user: User performing the operation
            **kwargs: Fields to update in NormAffiliation (organization, location, 
                     level_1, level_2, level_3)
            
        Returns:
            The updated ArticleAffiliation instance
        """
        if self.normalized:
            # Check if we're updating any unique_together fields
            unique_fields = ('organization', 'location', 'level_1', 'level_2', 'level_3')
            updating_unique = any(field in kwargs for field in unique_fields)
            
            if updating_unique:
                # Build the target combination of unique_together values
                target_values = {}
                for field in unique_fields:
                    if field in kwargs:
                        target_values[field] = kwargs[field]
                    else:
                        target_values[field] = getattr(self.normalized, field, None)
                
                # Check if another NormAffiliation with this combination already exists
                from django.db.models import Q
                existing = NormAffiliation.objects.filter(
                    organization=target_values['organization'],
                    location=target_values['location'],
                    level_1=target_values['level_1'],
                    level_2=target_values['level_2'],
                    level_3=target_values['level_3'],
                ).exclude(pk=self.normalized.pk).first()
                
                if existing:
                    # Reuse the existing NormAffiliation instead of updating
                    self.normalized = existing
                else:
                    # Safe to update the current normalized affiliation
                    for key, value in kwargs.items():
                        if hasattr(self.normalized, key):
                            setattr(self.normalized, key, value)
                    self.normalized.updated_by = user
                    self.normalized.save()
            else:
                # Only updating non-unique fields, safe to update directly
                for key, value in kwargs.items():
                    if hasattr(self.normalized, key):
                        setattr(self.normalized, key, value)
                self.normalized.updated_by = user
                self.normalized.save()
        else:
            # Create new normalized affiliation
            self.normalized = NormAffiliation.create(user=user, **kwargs)
        
        self.updated_by = user
        self.save()
        return self

    def clear_normalized(self, user):
        """
        Remove the link to the normalized affiliation.
        
        Args:
            user: User performing the operation
            
        Returns:
            The updated ArticleAffiliation instance
        """
        self.normalized = None
        self.updated_by = user
        self.save()
        return self


class ContribCollab(CollabMixin, CommonControlField):
    """
    Represents a collaboration (research group or consortium) associated with 
    an article contributor's affiliation.
    
    This model is used to track when contributors work as part of a larger
    collaboration, such as research groups, consortiums, or multi-institutional
    initiatives. It links a collaboration name to a specific article and 
    optionally to an affiliation.
    
    Use cases:
        - Research consortiums (e.g., "COVID-19 Research Network")
        - Multi-institutional research groups
        - Collaborative initiatives credited in publications
    
    Inherits from CollabMixin (which provides the collab field) and
    CommonControlField (for audit fields).
    """
    article = ParentalKey(
        Article,
        on_delete=models.CASCADE,
        related_name="contrib_collabs",
        verbose_name=_("Article"),
    )

    affiliation = models.ForeignKey(
        ArticleAffiliation,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="contrib_collabs",
        verbose_name=_("Affiliation"),
    )

    panels = [
        AutocompletePanel("article"),
        AutocompletePanel("affiliation"),
        FieldPanel("collab"),
    ]

    base_form_class = CoreAdminModelForm

    class Meta:
        indexes = [
            models.Index(fields=["article"]),
            models.Index(fields=["affiliation"]),
        ]

    def __str__(self):
        parts = [str(self.article)]
        if self.collab:
            parts.append(self.collab)
        if self.affiliation:
            parts.append(str(self.affiliation))
        return " - ".join(parts)

    @classmethod
    def get(cls, article, collab, affiliation=None, **kwargs):
        """
        Get a contrib collab by article, collab, and affiliation or other parameters.
        
        Args:
            article: Article instance (required)
            collab: Collaboration name (required)
            affiliation: ArticleAffiliation instance (optional)
            **kwargs: Additional filter parameters
            
        Returns:
            ContribCollab instance
            
        Raises:
            ValueError: If article or collab is not provided
            cls.DoesNotExist: If no matching instance found
        """
        if not article:
            raise ValueError("ContribCollab.get requires article parameter")
        if not collab:
            raise ValueError("ContribCollab.get requires collab parameter")
        
        params = {"article": article, "collab": collab}
        if affiliation:
            params["affiliation"] = affiliation
        params.update(kwargs)
        
        try:
            return cls.objects.get(**params)
        except cls.MultipleObjectsReturned:
            return cls.objects.filter(**params).first()

    @classmethod
    def create(cls, user, article, collab, affiliation=None, **kwargs):
        """
        Create a new contrib collab.
        
        Args:
            user: User creating the instance
            article: Article instance (required)
            collab: Collaboration name (required)
            affiliation: ArticleAffiliation instance (optional)
            **kwargs: Additional field values
            
        Returns:
            New ContribCollab instance
            
        Raises:
            ValueError: If article or collab is not provided
        """
        if not article:
            raise ValueError("ContribCollab.create requires article parameter")
        if not collab:
            raise ValueError("ContribCollab.create requires collab parameter")
        
        obj = cls()
        obj.article = article
        obj.collab = collab
        if affiliation:
            obj.affiliation = affiliation
        
        # Set any additional fields from kwargs
        for key, value in kwargs.items():
            if hasattr(obj, key):
                setattr(obj, key, value)
        
        if user:
            obj.creator = user
        
        obj.save()
        return obj

    @classmethod
    def create_or_update(cls, user, article, collab, affiliation=None, **kwargs):
        """
        Create a new contrib collab or update an existing one.
        
        Lookup strategy: Uses article + collab + affiliation (if provided) to find existing record.
        If a record exists with these identifiers, it will be updated. Otherwise, a new one is created.
        
        Args:
            user: User creating/updating the instance
            article: Article instance (required)
            collab: Collaboration name (required)
            affiliation: ArticleAffiliation instance (optional, used for lookup)
            **kwargs: Additional field values
            
        Returns:
            ContribCollab instance (created or updated)
            
        Raises:
            ValueError: If article or collab is not provided
        """
        if not article:
            raise ValueError("ContribCollab.create_or_update requires article parameter")
        if not collab:
            raise ValueError("ContribCollab.create_or_update requires collab parameter")
        
        try:
            # Build lookup parameters
            lookup_params = {"article": article, "collab": collab}
            if affiliation:
                lookup_params["affiliation"] = affiliation
            
            obj = cls.get(article=article, collab=collab, affiliation=affiliation, **kwargs)
            
            # Update fields
            if affiliation is not None:
                obj.affiliation = affiliation
            
            # Update any additional fields from kwargs
            for key, value in kwargs.items():
                if hasattr(obj, key):
                    setattr(obj, key, value)
            
            if user:
                obj.updated_by = user
            
            obj.save()
            return obj
            
        except cls.DoesNotExist:
            return cls.create(user=user, article=article, collab=collab, affiliation=affiliation, **kwargs)


class ContribPerson(ResearchNameMixin, CommonControlField):
    """
    Represents a person contributor associated with an article.
    
    This model tracks individual contributors to an article, including their
    personal information (name, ORCID, email) and affiliation details.
    
    Inherits from ResearchNameMixin (which provides name-related fields like
    given_names, last_name, suffix, fullname, declared_name) and CommonControlField
    (for audit fields).
    """
    article = ParentalKey(
        Article,
        on_delete=models.CASCADE,
        related_name="contrib_persons",
        verbose_name=_("Article"),
    )
    
    affiliation = models.ForeignKey(
        ArticleAffiliation,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="contrib_persons",
        verbose_name=_("Affiliation"),
    )
    
    orcid = models.CharField(
        _("ORCID"),
        max_length=19,  # ORCID format: 0000-0002-1825-0097 (19 chars: 16 digits + 3 hyphens)
        null=True,
        blank=True,
        help_text=_("ORCID identifier (e.g., 0000-0002-1825-0097)"),
    )
    
    email = models.EmailField(
        _("Email"),
        max_length=254,
        null=True,
        blank=True,
    )
    
    panels = [
        AutocompletePanel("article"),
        FieldPanel("declared_name"),
        FieldPanel("given_names"),
        FieldPanel("last_name"),
        FieldPanel("suffix"),
        FieldPanel("fullname"),
        FieldPanel("orcid"),
        FieldPanel("email"),
        AutocompletePanel("affiliation"),
    ]
    
    base_form_class = CoreAdminModelForm
    
    class Meta:
        indexes = [
            models.Index(fields=["article"]),
            models.Index(fields=["affiliation"]),
            models.Index(fields=["orcid"]),
        ]
    
    def __str__(self):
        parts = [str(self.article)]
        if self.names:
            parts.append(self.names)
        if self.affiliation:
            parts.append(str(self.affiliation))
        return " - ".join(parts)
    
    @property
    def data(self):
        return dict(
            article=self.article,
            declared_name=self.declared_name,
            orcid=self.orcid,
            given_names=self.given_names,
            last_name=self.last_name,
            suffix=self.suffix
        )
    
    def get_formatted_fullname(self, use_comma_separator=True, suffix_position="end"):
        """
        Get formatted full name from name components.
        
        Args:
            use_comma_separator: If True, adds comma separator after last_name and other parts (default: True)
            suffix_position: Position of suffix - "end" for "last_name, suffix, given_names" (default)
                           or "after_given" for "last_name, given_names, suffix"
        
        Returns:
            Formatted name string or None if no name components available
            
        Raises:
            ValueError: If suffix_position is not "end" or "after_given"
        """
        if suffix_position not in ("end", "after_given"):
            raise ValueError(f"suffix_position must be 'end' or 'after_given', got '{suffix_position}'")
        
        if not any([self.last_name, self.given_names, self.suffix]):
            return None
        
        parts = []
        
        if self.last_name:
            parts.append(self.last_name)
        
        if suffix_position == "end" and self.suffix:
            parts.append(self.suffix)
        
        if self.given_names:
            parts.append(self.given_names)
        
        if suffix_position == "after_given" and self.suffix:
            parts.append(self.suffix)
        
        sep = ", " if use_comma_separator else " "
        return sep.join(parts)
    
    @property
    def names(self):
        """
        Get the best available name representation.
        
        Returns fullname if available, otherwise declared_name if available,
        otherwise returns formatted name from components without comma separators
        (e.g., "Silva Jr Paulo" instead of "Silva, Jr, Paulo").
        
        Returns:
            Name string or None if no name information available
        """
        return self.fullname or self.declared_name or self.get_formatted_fullname(use_comma_separator=False, suffix_position="end")
    
    @classmethod
    def get(cls, article, declared_name=None, orcid=None, given_names=None, 
            last_name=None, suffix=None, affiliation=None):
        """
        Get a contrib person by article and identifying parameters.
        
        Args:
            article: Article instance (required)
            declared_name: Declared name of the person (optional)
            orcid: ORCID identifier (optional)
            given_names: Given names (optional)
            last_name: Last name (optional)
            suffix: Name suffix (optional)
            affiliation: ArticleAffiliation instance (optional). When given,
                it is part of the lookup, since the same person has one
                record per affiliation.
            
        Returns:
            ContribPerson instance
            
        Raises:
            ValueError: If article is not provided
            cls.DoesNotExist: If no matching instance found
        """
        if not article:
            raise ValueError("ContribPerson.get requires article parameter")
        
        params = dict(
            article=article,
            declared_name=declared_name,
            orcid=orcid,
            given_names=given_names,
            last_name=last_name,
            suffix=suffix,
        )
        if affiliation is not None:
            params["affiliation"] = affiliation
        try:
            return cls.objects.get(**params)
        except cls.MultipleObjectsReturned:
            return cls.objects.filter(**params).first()
    
    @classmethod
    def create(cls, user, article, declared_name=None, given_names=None, 
               last_name=None, suffix=None, orcid=None, email=None, 
               affiliation=None):
        """
        Create a new contrib person.
        
        Args:
            user: User creating the instance
            article: Article instance (required)
            declared_name: Declared name of the person (optional)
            given_names: Given names (optional)
            last_name: Last name (optional)
            suffix: Name suffix (optional)
            orcid: ORCID identifier (optional)
            email: Email address (optional)
            affiliation: ArticleAffiliation instance (optional)
            
        Returns:
            New ContribPerson instance
            
        Raises:
            ValueError: If article is not provided
        """
        if not article:
            raise ValueError("ContribPerson.create requires article parameter")
        
        obj = cls()
        obj.article = article
        if declared_name is not None:
            obj.declared_name = declared_name
        if given_names is not None:
            obj.given_names = given_names
        if last_name is not None:
            obj.last_name = last_name
        if suffix is not None:
            obj.suffix = suffix
        if orcid is not None:
            obj.orcid = orcid
        if email is not None:
            obj.email = email
        if affiliation is not None:
            obj.affiliation = affiliation
        
        if user:
            obj.creator = user

        try:
            obj.save()
            return obj
        except IntegrityError:
            return cls.get(
                article, declared_name, orcid, given_names, last_name, suffix,
                affiliation=affiliation,
            )
    
    @classmethod
    def create_or_update(cls, user, article, declared_name=None, given_names=None,
                        last_name=None, suffix=None, orcid=None, email=None,
                        affiliation=None):
        """
        Create a new contrib person or update an existing one.
        
        Lookup strategy: Uses article + declared_name + orcid + given_names + 
        last_name + suffix + affiliation (when provided) to find existing record. If a record 
        exists with these identifiers, it will be updated. Otherwise, a new one 
        is created.
        
        Args:
            user: User creating/updating the instance
            article: Article instance (required)
            declared_name: Declared name of the person (optional)
            given_names: Given names (optional)
            last_name: Last name (optional)
            suffix: Name suffix (optional)
            orcid: ORCID identifier (optional)
            email: Email address (optional)
            affiliation: ArticleAffiliation instance (optional)
            
        Returns:
            ContribPerson instance (created or updated)
            
        Raises:
            ValueError: If article is not provided
        """
        if not article:
            raise ValueError("ContribPerson.create_or_update requires article parameter")
        
        try:
            obj = cls.get(
                article, declared_name, orcid, given_names, last_name, suffix,
                affiliation=affiliation,
            )
            
            # Update fields (including those used in lookup for consistency)
            if declared_name is not None:
                obj.declared_name = declared_name
            if given_names is not None:
                obj.given_names = given_names
            if last_name is not None:
                obj.last_name = last_name
            if suffix is not None:
                obj.suffix = suffix
            if orcid is not None:
                obj.orcid = orcid
            if email is not None:
                obj.email = email
            if affiliation is not None:
                obj.affiliation = affiliation
            
            if user:
                obj.updated_by = user
            
            obj.save()
            return obj
            
        except cls.DoesNotExist:
            return cls.create(
                user=user,
                article=article,
                declared_name=declared_name,
                given_names=given_names,
                last_name=last_name,
                suffix=suffix,
                orcid=orcid,
                email=email,
                affiliation=affiliation
            )
    
    def add_orcid(self, user, orcid):
        """
        Add or update the ORCID identifier for this contributor.
        
        Args:
            user: User performing the operation
            orcid: ORCID identifier string
            
        Returns:
            The updated ContribPerson instance
        """
        self.orcid = orcid
        self.updated_by = user
        self.save()
        return self
    
    def add_raw_affiliation(self, user, raw_text=None, raw_institution_name=None, 
                           raw_country_name=None, raw_country_code=None, 
                           raw_state_name=None, raw_state_acron=None, 
                           raw_city_name=None, raw_level_1=None, 
                           raw_level_2=None, raw_level_3=None):
        """
        Add or update raw affiliation data for this contributor.
        
        Creates or updates an ArticleAffiliation with raw affiliation information
        and links it to this ContribPerson.
        
        Args:
            user: User performing the operation
            raw_text: Raw affiliation text (optional)
            raw_institution_name: Raw institution name (optional)
            raw_country_name: Raw country name (optional)
            raw_country_code: Raw country code (optional)
            raw_state_name: Raw state name (optional)
            raw_state_acron: Raw state acronym (optional)
            raw_city_name: Raw city name (optional)
            raw_level_1: Raw first level division (optional)
            raw_level_2: Raw second level division (optional)
            raw_level_3: Raw third level division (optional)
            
        Returns:
            The updated ContribPerson instance
        """
        # Build kwargs for ArticleAffiliation
        aff_kwargs = {}
        if raw_text:
            aff_kwargs["raw_text"] = raw_text
        if raw_institution_name:
            aff_kwargs["raw_institution_name"] = raw_institution_name
        if raw_country_name:
            aff_kwargs["raw_country_name"] = raw_country_name
        if raw_country_code:
            aff_kwargs["raw_country_code"] = raw_country_code
        if raw_state_name:
            aff_kwargs["raw_state_name"] = raw_state_name
        if raw_state_acron:
            aff_kwargs["raw_state_acron"] = raw_state_acron
        if raw_city_name:
            aff_kwargs["raw_city_name"] = raw_city_name
        if raw_level_1:
            aff_kwargs["raw_level_1"] = raw_level_1
        if raw_level_2:
            aff_kwargs["raw_level_2"] = raw_level_2
        if raw_level_3:
            aff_kwargs["raw_level_3"] = raw_level_3
        
        # Create or update the affiliation
        affiliation = ArticleAffiliation.create_or_update(
            user=user,
            article=self.article,
            **aff_kwargs
        )
        
        # Link it to this contrib person
        self.affiliation = affiliation
        self.updated_by = user
        self.save()
        return self
    
    def add_normalized_affiliation(self, user, organization=None, location=None,
                                   level_1=None, level_2=None, level_3=None):
        """
        Add normalized affiliation data to this contributor's affiliation.
        
        This method completes the affiliation.normalized field by creating or
        updating a NormAffiliation and linking it to the ArticleAffiliation.
        If this ContribPerson doesn't have an affiliation yet, one will be created.
        
        Args:
            user: User performing the operation
            organization: Organization instance (optional)
            location: Location instance (optional)
            level_1: First level of organization division (optional)
            level_2: Second level of organization division (optional)
            level_3: Third level of organization division (optional)
            
        Returns:
            The updated ContribPerson instance
        """
        # If no affiliation exists, create one first
        if not self.affiliation:
            self.affiliation = ArticleAffiliation.create(
                user=user,
                article=self.article
            )
        
        # Add normalized affiliation to the ArticleAffiliation
        self.affiliation.set_normalized(
            user=user,
            organization=organization,
            location=location,
            level_1=level_1,
            level_2=level_2,
            level_3=level_3
        )
        self.updated_by = user
        self.save()
        return self


class Credit(models.Model):
    """CRediT role of a ContribPerson."""

    class Role(models.TextChoices):
        CONCEPTUALIZATION = (
            "https://credit.niso.org/contributor-roles/conceptualization/",
            _("Conceptualization"),
        )
        DATA_CURATION = (
            "https://credit.niso.org/contributor-roles/data-curation/",
            _("Data curation"),
        )
        FORMAL_ANALYSIS = (
            "https://credit.niso.org/contributor-roles/formal-analysis/",
            _("Formal analysis"),
        )
        FUNDING_ACQUISITION = (
            "https://credit.niso.org/contributor-roles/funding-acquisition/",
            _("Funding acquisition"),
        )
        INVESTIGATION = (
            "https://credit.niso.org/contributor-roles/investigation/",
            _("Investigation"),
        )
        METHODOLOGY = (
            "https://credit.niso.org/contributor-roles/methodology/",
            _("Methodology"),
        )
        PROJECT_ADMINISTRATION = (
            "https://credit.niso.org/contributor-roles/project-administration/",
            _("Project administration"),
        )
        RESOURCES = (
            "https://credit.niso.org/contributor-roles/resources/",
            _("Resources"),
        )
        SOFTWARE = (
            "https://credit.niso.org/contributor-roles/software/",
            _("Software"),
        )
        SUPERVISION = (
            "https://credit.niso.org/contributor-roles/supervision/",
            _("Supervision"),
        )
        VALIDATION = (
            "https://credit.niso.org/contributor-roles/validation/",
            _("Validation"),
        )
        VISUALIZATION = (
            "https://credit.niso.org/contributor-roles/visualization/",
            _("Visualization"),
        )
        WRITING_ORIGINAL_DRAFT = (
            "https://credit.niso.org/contributor-roles/writing-original-draft/",
            _("Writing – original draft"),
        )
        WRITING_REVIEW_EDITING = (
            "https://credit.niso.org/contributor-roles/writing-review-editing/",
            _("Writing – review & editing"),
        )

    contrib_person = models.ForeignKey(
        ContribPerson,
        on_delete=models.CASCADE,
        related_name="credits",
        verbose_name=_("Contributor"),
    )
    role = models.CharField(
        _("Role"),
        max_length=80,
        choices=Role.choices,
    )

    panels = [
        AutocompletePanel("contrib_person"),
        FieldPanel("role"),
    ]

    class Meta:
        unique_together = [("contrib_person", "role")]
        ordering = ["id"]
        verbose_name = _("Credit")
        verbose_name_plural = _("Credits")

    def __str__(self):
        return f"{self.contrib_person} - {self.get_role_display()}"


class ArticleEvent(BaseEvent, CommonControlField, Orderable):
    """
    Registra eventos relacionados a um artigo específico.
    Herda de BaseEvent (name, detail, created) e CommonControlField (creator, updated_by, etc)
    """

    article = ParentalKey(
        Article,
        on_delete=models.CASCADE,
        related_name="events",
        verbose_name=_("Article"),
    )

    class Meta:
        ordering = ["-created", "-id"]  # Mais recente primeiro
        indexes = [
            models.Index(fields=["article", "-created"]),
            models.Index(fields=["name"]),
            models.Index(fields=["created"]),
        ]
        verbose_name = _("Article Event")
        verbose_name_plural = _("Article Events")

    panels = [
        FieldPanel("name"),
        FieldPanel("detail"),
        FieldPanel("created", read_only=True),
    ]

    def __str__(self):
        return f"{self.name} - {self.created.strftime('%Y-%m-%d %H:%M:%S')}"

    @classmethod
    def create(cls, user, article, name, detail=None):
        """
        Cria um novo evento para o artigo.

        Args:
            article: Instância do Article
            name: Nome do evento (ex: "validation_started", "export_completed")
            detail: Detalhes adicionais em formato JSON
            user: Usuário responsável pelo evento

        Returns:
            ArticleEvent instance

        Example:
            ArticleEvent.create(
                article=article_instance,
                name="validation_completed",
                detail={"status": "success", "errors": []},
                user=request.user
            )
        """
        try:
            obj = cls()
            obj.article = article
            obj.name = name
            obj.detail = detail
            obj.creator = user
            obj.save()
            return obj
        except Exception as e:
            raise EventSaveError(f"Unable to create article event: {e}")


class ArticleExporter(BaseExporter):
    """
    Controla exportações de fascículos para o ArticleMeta
    """

    parent = ParentalKey(
        Article,
        on_delete=models.CASCADE,
        related_name="exporter",
        verbose_name=_("Article"),
    )


class RelatedArticle(CommonControlField):
    """Relacionamento entre artigos via DOI."""

    article = ParentalKey(
        Article,
        on_delete=models.CASCADE,
        related_name="related_articles",
        verbose_name=_("Article"),
    )

    href = models.CharField(
        max_length=255,
        verbose_name=_("DOI"),
        help_text=_("Digital Object Identifier of the related article."),
    )
    ext_link_type = models.CharField(
        max_length=3,
        verbose_name=_("Link Type"),
        help_text=_("Type of external link."),
    )
    related_type = models.CharField(
        max_length=50,
        choices=choices.RELATED_ARTICLE_TYPE_CHOICES,
        verbose_name=_("Related Article Type"),
        help_text=_("Type of relationship between articles."),
    )
    related_article = models.ForeignKey(
        Article,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="target_relations",
        verbose_name=_("Related Article"),
        help_text=_("The related article instance, if available in the system."),
    )
    class Meta:
        unique_together = [('article', 'href', 'related_type')]
        indexes = [
            models.Index(fields=['article', 'href', 'related_type']),
            models.Index(fields=['href']),
        ]
        verbose_name = _("Related Article")
        verbose_name_plural = _("Related Articles")

    panels = [
        FieldPanel("href"),
        FieldPanel("ext_link_type"),
        FieldPanel("related_type"),
        AutocompletePanel("related_article"),
    ]

    base_form_class = CoreAdminModelForm

    def __str__(self):
        return f"{self.article} -> {self.href} {self.related_article} ({self.related_type})"

    @property
    def data(self):
        return {
            'href': self.href,
            'ext_link_type': self.ext_link_type,
            'related_type': self.related_type,
            'related_article_id': self.related_article.id if self.related_article else None,
        }

    @classmethod
    def get(cls, article, related_type, href):
        """Obtém um relacionamento específico."""
        return cls.objects.get(
            article=article,
            href=href,
            related_type=related_type,
        )

    @classmethod
    def create(cls, user, article, href, ext_link_type, related_type, related_article=None):
        """Cria um novo relacionamento entre artigos."""
        if not user:
            raise ValueError("User is required")
        if not article:
            raise ValueError("Article is required")
        if not href:
            raise ValueError("DOI value is required")
        if not ext_link_type:
            raise ValueError("External link type is required")
        if not related_type:
            raise ValueError("Related type is required")

        try:
            obj = cls()
            obj.article = article
            obj.href = href
            obj.ext_link_type = ext_link_type
            obj.related_type = related_type
            obj.related_article = related_article
            obj.creator = user
            obj.save()
            return obj
        except IntegrityError:
            return cls.get(article, related_type, href)

    @classmethod
    def create_or_update(cls, user, article, href, ext_link_type, related_type, related_article=None):
        """Obtém ou cria um relacionamento entre artigos."""
        try:
            if not related_article and ext_link_type == "doi":
                related_article = Article.objects.filter(doi__value__iexact=href).first()

            obj = cls.get(article, related_type, href)
            if obj.related_article != related_article:
                obj.related_article = related_article
                obj.updated_by = user
                obj.save()
            return obj
        except cls.DoesNotExist:
            return cls.create(user, article, href, ext_link_type, related_type, related_article)


class ArticlePeerReviewStats(Article):
    """
    Proxy model para análise de peer review com campos relacionados pré-carregados.
    """

    class Meta:
        proxy = True
        verbose_name = _("Peer Review Stats")
        verbose_name_plural = _("Peer Review Stats")

    # Informações básicas do artigo
    panels_basic_info = [
        FieldPanel("sps_pkg_name", read_only=True),
        AutocompletePanel("issue", read_only=True),
        AutocompletePanel("journal", read_only=True),
        FieldPanel("article_type", read_only=True),
        FieldPanel("data_availability_status", read_only=True),
    ]

    # Datas do processo de peer review
    panels_dates = [
        FieldPanel("preprint_dateiso", read_only=True),
        FieldPanel("received_dateiso", read_only=True),
        FieldPanel("accepted_dateiso", read_only=True),
    ]

    # Intervalos entre as datas (em dias)
    panels_intervals = [
        FieldPanel("days_preprint_to_received", read_only=True),
        FieldPanel("days_preprint_to_received_estimated", read_only=True),
        FieldPanel("days_received_to_accepted", read_only=True),
        FieldPanel("days_received_to_accepted_estimated", read_only=True),
        FieldPanel("days_accepted_to_published", read_only=True),
        FieldPanel("days_accepted_to_published_estimated", read_only=True),
        FieldPanel("days_preprint_to_published", read_only=True),
        FieldPanel("days_preprint_to_published_estimated", read_only=True),
        FieldPanel("days_receive_to_published", read_only=True),
        FieldPanel("days_receive_to_published_estimated", read_only=True),
    ]

    # Estatísticas completas
    panels_statistics = [
        FieldPanel("peer_review_stats", read_only=True),
    ]

    edit_handler = TabbedInterface(
        [
            ObjectList(panels_basic_info, heading=_("Basic Information")),
            ObjectList(panels_dates, heading=_("Key Dates")),
            ObjectList(panels_intervals, heading=_("Time Intervals")),
            ObjectList(panels_statistics, heading=_("Complete Statistics")),
        ]
    )

    def get_queryset(self, request):
        """QuerySet otimizado com select_related e prefetch_related"""
        return self.objects.select_related(
            'journal',
            'issue',
            'journal__official',
        ).prefetch_related(
            'doi',
            'titles',
            'languages',
        )
