import logging
import os
import sys
import traceback
from datetime import datetime
from functools import cached_property
from zlib import crc32

from django.core.files.base import ContentFile
from django.db import IntegrityError, models, transaction
from django.db.models import Count, F, Prefetch, Q
from django.utils.translation import gettext_lazy as _
from modelcluster.fields import ParentalKey
from modelcluster.models import ClusterableModel
from packtools.sps.pid_provider import v3_gen, xml_sps_adapter
from packtools.sps.pid_provider.xml_sps_lib import XMLWithPre
from wagtail.admin.panels import FieldPanel, InlinePanel, ObjectList, TabbedInterface
from wagtail.contrib.settings.models import BaseGenericSetting, register_setting
from wagtailautocomplete.edit_handlers import AutocompletePanel

from collection.models import Collection
from core.forms import CoreAdminModelForm
from core.models import CommonControlField
from core.utils.profiling_tools import (  # ajuste o import conforme sua estrutura
    profile_classmethod,
    profile_method,
    profile_property,
    profile_staticmethod,
)
from core.widgets import ReadOnlyPrettyJSONWidget
from pid_provider import choices, exceptions
from pid_provider.multi_collection import (
    get_journal_pid_from_v2,
)
from pid_provider.query_params import (
    QueryBuilderPidProviderXML,
    fix_get_article_data,
    fix_get_data_to_compare,
    fix_xml_with_pre_data,
    get_best_match,
    select_record,
    zero_to_none,
)
from tracker.models import UnexpectedEvent

PARTIAL_BODY_MAX = 300

try:
    from django_prometheus.models import ExportModelOperationsMixin

    COLLECTION_PREFIX = "scielojournal"
except ImportError:
    COLLECTION_PREFIX = "journalproc"

    class BasePidProviderXML:
        """Base class for exportable models."""

        class Meta:
            abstract = True

else:

    class BasePidProviderXML(
        ExportModelOperationsMixin("pidproviderxml"),
    ):
        """Base class for exportable models."""

        class Meta:
            abstract = True


LOGGER = logging.getLogger(__name__)
LOGGER_FMT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"


class XMLVersionXmlWithPreError(Exception): ...


class XMLVersionLatestError(Exception): ...


class XMLVersionGetError(Exception): ...


class PidProviderXMLPidV3ConflictError(Exception): ...


class PidProviderXMLPidV2ConflictError(Exception): ...


class PidProviderXMLPidAOPConflictError(Exception): ...


def string_to_5_digits(input_string):
    return (crc32(input_string.encode()) & 0xFFFFFFFF) % 100000


def utcnow():
    return datetime.utcnow()
    # return datetime.utcnow().isoformat().replace("T", " ") + "Z"


def xml_directory_path(instance, filename):
    sps_pkg_name = instance.pid_provider_xml.pkg_name
    subdirs = sps_pkg_name.split("-")
    subdir_sps_pkg_name = "/".join(subdirs)
    return f"pid_provider/{subdir_sps_pkg_name}/{filename}"


def xml_url_zipfile_path(instance, filename):
    """Mantido porque a migração histórica 0015 referencia este callback."""
    url_hash = abs(hash(instance.url)) % (10**8)
    return f"pid_provider/xmlurl/{url_hash}/{filename}"


class XMLVersion(CommonControlField):
    """
    Tem função de guardar a versão do XML

    A versão do XML de cada coleção, quando o periódico está em mais de uma
    coleção, é indicada por CollectionPidV2.current_version
    """

    # registro técnico: o índice de referências do Wagtail (telas de uso do
    # admin) não se aplica e custa várias consultas a cada gravação
    wagtail_reference_index_ignore = True

    pid_provider_xml = models.ForeignKey(
        "PidProviderXML", null=True, blank=True, on_delete=models.SET_NULL
    )
    file = models.FileField(
        upload_to=xml_directory_path, null=True, blank=True, max_length=300
    )
    finger_print = models.CharField(max_length=64, null=True, blank=True)

    class Meta:
        ordering = ["-created"]
        indexes = [
            models.Index(fields=["pid_provider_xml"]),
            models.Index(fields=["finger_print"]),
        ]

    def __str__(self):
        return f"{self.pid_provider_xml.pkg_name if self.pid_provider_xml else '-'} {self.created}"

    @classmethod
    @profile_classmethod
    def create(
        cls,
        user,
        pid_provider_xml,
        xml_with_pre,
        finger_print=None,
    ):
        # finger_print serializa o XML inteiro: calculado uma única vez
        finger_print = finger_print or xml_with_pre.finger_print
        try:
            obj = cls()
            obj.pid_provider_xml = pid_provider_xml
            obj.finger_print = finger_print
            obj.creator = user
            obj.save_file(
                f"{pid_provider_xml.v3}.xml", xml_with_pre.tostring(pretty_print=True)
            )
            obj.save()
            return obj
        except IntegrityError:
            return cls.get(pid_provider_xml, finger_print)

    def save_file(self, filename, content):
        """
        Grava o arquivo sem gravar o registro: quem chama grava o registro
        """
        if self.file:
            try:
                self.file.delete(save=False)
            except Exception as e:
                logging.exception(e)
        self.file.save(filename, ContentFile(content), save=False)
        # Core: atualiza as contagens de elementos visuais dos artigos
        self._update_linked_article_visual_counts()

    def _update_linked_article_visual_counts(self):
        from article.models import Article

        if not self.pid_provider_xml_id or not self.file:
            return
        articles = Article.objects.filter(pp_xml_id=self.pid_provider_xml_id)
        if not articles:
            return
        xmltree = self.xml_with_pre.xmltree
        user = self.updated_by or self.creator
        for article in articles:
            article.create_or_update_article_visual_counts(user, xmltree=xmltree)

    def is_equal_to(self, xml_with_pre):
        return os.path.isfile(self.file.path) and (
            self.finger_print == xml_with_pre.finger_print
        )

    @property
    def xml_with_pre(self):
        try:
            for item in XMLWithPre.create(path=self.file.path):
                return item
        except Exception as e:
            raise XMLVersionXmlWithPreError(
                _("Unable to get xml with pre (XMLVersion) {}: {} {}").format(
                    self.pid_provider_xml.v3, type(e), e
                )
            )

    @cached_property
    def xml(self):
        try:
            return self.xml_with_pre.tostring(pretty_print=True)
        except XMLVersionXmlWithPreError as e:
            return str(e)
        except FileNotFoundError as e:
            return None

    @classmethod
    @profile_classmethod
    def get(cls, pid_provider_xml, finger_print):
        """
        Retorna última versão se finger_print corresponde
        """
        if not pid_provider_xml or not finger_print:
            raise XMLVersionGetError(
                "XMLVersion.get requires pid_provider_xml and xml_with_pre parameters"
            )
        found = cls.objects.filter(
            pid_provider_xml=pid_provider_xml, finger_print=finger_print
        ).latest("created")
        if found:
            return found
        raise cls.DoesNotExist(f"{pid_provider_xml} {finger_print}")

    @classmethod
    @profile_classmethod
    def get_or_create(cls, user, pid_provider_xml, xml_with_pre):
        # finger_print serializa o XML inteiro: calculado uma única vez
        finger_print = xml_with_pre.finger_print
        try:
            latest = cls.get(pid_provider_xml, finger_print)
            try:
                file_exist = os.path.isfile(latest.file.path)
            except (AttributeError, TypeError, ValueError) as e:
                file_exist = False
            if file_exist:
                return latest
            latest.save_file(
                f"{pid_provider_xml.v3}.xml",
                xml_with_pre.tostring(pretty_print=True),
            )
            latest.save()
            return latest
        except cls.DoesNotExist:
            return cls.create(
                user=user,
                pid_provider_xml=pid_provider_xml,
                xml_with_pre=xml_with_pre,
                finger_print=finger_print,
            )


class PidProviderConfig(CommonControlField, ClusterableModel):
    """
    Tem função de guardar XML que falhou no registro
    """

    pid_provider_api_post_xml = models.CharField(
        _("XML Post URI"), max_length=2048, null=True, blank=True
    )
    pid_provider_api_get_token = models.CharField(
        _("Get Token URI"), max_length=2048, null=True, blank=True
    )
    timeout = models.IntegerField(_("Timeout"), null=True, blank=True)
    api_username = models.CharField(
        _("API Username"), max_length=150, null=True, blank=True
    )
    api_password = models.CharField(
        _("API Password"), max_length=255, null=True, blank=True
    )

    def __unicode__(self):
        return f"{self.pid_provider_api_post_xml}"

    def __str__(self):
        return f"{self.pid_provider_api_post_xml}"

    @classmethod
    @profile_classmethod
    def get_or_create(
        cls,
        creator=None,
        pid_provider_api_post_xml=None,
        pid_provider_api_get_token=None,
        api_username=None,
        api_password=None,
        timeout=None,
    ):
        obj = cls.objects.first()
        if obj is None:
            obj = cls()
            obj.pid_provider_api_post_xml = pid_provider_api_post_xml
            obj.pid_provider_api_get_token = pid_provider_api_get_token
            obj.api_username = api_username
            obj.api_password = api_password
            obj.timeout = timeout
            obj.creator = creator
            obj.save()
        return obj

    panels = [
        FieldPanel("pid_provider_api_post_xml"),
        FieldPanel("pid_provider_api_get_token"),
        FieldPanel("api_username"),
        FieldPanel("api_password"),
        FieldPanel("timeout"),
    ]

    base_form_class = CoreAdminModelForm


class OtherPid(CommonControlField):
    """
    Registro de PIDs (associados a um PidProviderXML) cujo valor difere do valor atribuído
    """

    # registro técnico: o índice de referências do Wagtail (telas de uso do
    # admin) não se aplica e custa várias consultas a cada gravação
    wagtail_reference_index_ignore = True

    pid_provider_xml = ParentalKey(
        "PidProviderXML",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="other_pid",
    )
    pid_type = models.CharField(_("PID type"), max_length=7, null=True, blank=True)
    pid_in_xml = models.CharField(
        _("PID pid_in_xml"), max_length=64, null=True, blank=True
    )
    version = models.ForeignKey(
        XMLVersion, null=True, blank=True, on_delete=models.SET_NULL
    )

    panels = [
        # FieldPanel("pid_provider_xml", read_only=True),
        FieldPanel("pid_type", read_only=True),
        FieldPanel("pid_in_xml", read_only=True),
        AutocompletePanel("version", read_only=True),
    ]

    class Meta:
        indexes = [
            models.Index(fields=["pid_provider_xml", "pid_in_xml", "version"]),
        ]

    def __str__(self):
        return f"{self.pid_type} {self.pid_in_xml} {self.created}"

    @classmethod
    @profile_classmethod
    def get_or_create(cls, pid_type, pid_in_xml, version, user, pid_provider_xml):
        # version é opcional:
        # PidProviderXML.current_version fica vazio (ver CollectionPidV2)
        if pid_in_xml and pid_type and user and pid_provider_xml:
            try:
                obj = cls.objects.get(
                    pid_provider_xml=pid_provider_xml,
                    pid_type=pid_type,
                    pid_in_xml=pid_in_xml,
                    version=version,
                )
            except cls.DoesNotExist:
                obj = cls()
                obj.creator = user
                obj.pid_provider_xml = pid_provider_xml
                obj.pid_type = pid_type
                obj.pid_in_xml = pid_in_xml
                obj.version = version
                obj.save()

            return obj
        raise ValueError(
            f"OtherPid.get_or_create requires pid_in_xml ({pid_in_xml}) and pid_type ({pid_type}) and user ({user}) and pid_provider_xml ({pid_provider_xml})"
        )

    @property
    def created_updated(self):
        return self.updated or self.created


class CollectionPidV2(CommonControlField):
    """
    Registro do PID v2 e da versão do XML do documento em cada coleção,
    quando o periódico está em mais de uma coleção.

    Um mesmo periódico pode estar em mais de uma coleção com PIDs
    (issn_scielo) e/ou acrônimos diferentes e, consequentemente, seus
    artigos têm PIDs v2 e XML diferentes em cada coleção.
    Ex.: Psicologia USP
    - scl: S0103-65642009000300003
    - psi: S1678-51772009000300003

    PidProviderXML.v2 e PidProviderXML.current_version mantêm os
    dados da única coleção do documento, seja nacional, temática ou
    independente, ou, se o documento está em mais de uma coleção, os da
    coleção nacional, e nunca ficam vazios (ver
    PidProviderXML.updates_current_version e
    PidProviderXML.add_collections). Não são alterados pelas migrações:
    documentos registrados antes de CollectionPidV2 são completados ao
    serem reprocessados.

    Para obter a versão / pid v2 de uma coleção, preferir CollectionPidV2
    (ver get_current_version).
    """

    # registro técnico: o índice de referências do Wagtail (telas de uso do
    # admin) não se aplica e custa várias consultas a cada gravação
    wagtail_reference_index_ignore = True

    pid_provider_xml = ParentalKey(
        "PidProviderXML",
        on_delete=models.CASCADE,
        related_name="collection_pids_v2",
    )
    collection = models.ForeignKey(
        Collection, null=True, blank=True, on_delete=models.SET_NULL
    )
    pid_v2 = models.CharField(_("v2"), max_length=24, null=True, blank=True)
    journal_acron = models.CharField(
        _("Journal acronym"), max_length=25, null=True, blank=True
    )
    # versão atual do XML recebido desta coleção
    current_version = models.ForeignKey(
        XMLVersion, on_delete=models.SET_NULL, null=True, blank=True
    )
    # nome do pacote SPS obtido de current_version
    sps_pkg_name = models.CharField(
        _("SPS package name"), max_length=100, null=True, blank=True
    )

    panels = [
        FieldPanel("collection", read_only=True),
        FieldPanel("journal_acron", read_only=True),
        FieldPanel("pid_v2", read_only=True),
        FieldPanel("sps_pkg_name", read_only=True),
        AutocompletePanel("current_version", read_only=True),
    ]

    class Meta:
        unique_together = [("pid_provider_xml", "collection")]
        indexes = [
            models.Index(fields=["pid_v2"]),
            models.Index(
                fields=["sps_pkg_name"], name="pid_provide_sps_pkg_8e5c4f_idx"
            ),
        ]

    def __str__(self):
        return f"{self.collection} {self.journal_acron} {self.pid_v2}"

    def set_sps_pkg_name(self, raise_error=True, xml_with_pre=None):
        """
        Obtém sps_pkg_name, para identificação humana, construído a partir
        de current_version.xml_with_pre, que é a versão do XML de
        pid_provider_xml na coleção.

        Não usa xml_with_pre.sps_pkg_name, que prioriza o nome do arquivo,
        que, em XMLVersion, é o pid v3 (chave determinística).

        build_sps_pkg_name depende de vários dados do XML e levanta
        ValueError na falta deles; neste caso mantém o nome atual
        (ex.: copiado de SPSPkg), exceto se for o pid v3.

        xml_with_pre: XML de current_version já em memória (ex.: no
        registro), evita ler e analisar novamente o arquivo da versão
        """
        if not self.current_version:
            return
        try:
            xml_with_pre = xml_with_pre or self.current_version.xml_with_pre
            self.sps_pkg_name = xml_with_pre.build_sps_pkg_name() or None
        except Exception as e:
            if self.sps_pkg_name and self.sps_pkg_name == self.pid_provider_xml.v3:
                self.sps_pkg_name = None
            if raise_error:
                raise
            logging.exception(e)

    @classmethod
    def get_ids_to_complete_sps_pkg_name(cls, force_update=False):
        """
        Ids dos registros cujo sps_pkg_name deve ser obtido de current_version
        """
        items = cls.objects.filter(current_version__isnull=False)
        if not force_update:
            # sem nome ou com o pid v3 no lugar do nome do pacote
            items = items.filter(
                Q(sps_pkg_name__isnull=True) | Q(sps_pkg_name=F("pid_provider_xml__v3"))
            )
        return items.order_by("id").values_list("id", flat=True)

    @classmethod
    def complete_sps_pkg_name(cls, user, ids):
        """
        Preenche sps_pkg_name dos registros (ids) a partir de
        current_version.xml_with_pre.build_sps_pkg_name()

        A leitura do XML é lenta, por isso é feita por lotes de ids
        (ver task_complete_collection_pid_v2_sps_pkg_name)
        """
        items = cls.objects.filter(id__in=ids, current_version__isnull=False)
        result = {"updated": 0, "failed": 0}
        for item in items.select_related("current_version").iterator():
            try:
                item.set_sps_pkg_name()
                item.updated_by = user
                item.save(update_fields=["sps_pkg_name", "updated_by", "updated"])
                result["updated"] += 1
            except Exception as e:
                result["failed"] += 1
                exc_type, exc_value, exc_traceback = sys.exc_info()
                UnexpectedEvent.create(
                    exception=e,
                    exc_traceback=exc_traceback,
                    detail={
                        "operation": "CollectionPidV2.complete_sps_pkg_name",
                        "collection_pid_v2_id": item.id,
                        "pid_v2": item.pid_v2,
                    },
                )
        return result

    @staticmethod
    def is_equal_to(pid_provider_xml, xml_with_pre, collection_acron=None):
        """
        Compara o XML com a versão registrada da coleção do XML
        (collection_acron, na falta, a coleção de origem do XML)
        """
        collection_acron = collection_acron or xml_with_pre.collection
        if not pid_provider_xml or not pid_provider_xml.pk or not collection_acron:
            return False
        item = (
            pid_provider_xml.collection_pids_v2.filter(
                collection__acron3=collection_acron, current_version__isnull=False
            )
            .select_related("current_version")
            .first()
        )
        return bool(item and item.current_version.is_equal_to(xml_with_pre))

    @property
    def journal_pid(self):
        # ISSN adotado como PID do periódico na coleção (issn_scielo)
        return get_journal_pid_from_v2(self.pid_v2)

    @classmethod
    def get(cls, pid_provider_xml, collection):
        return cls.objects.get(pid_provider_xml=pid_provider_xml, collection=collection)

    @classmethod
    def get_or_create(
        cls, user, pid_provider_xml_id, collection, pid_v2=None, journal_acron=None
    ):
        """
        Obtém ou cria o registro do documento na coleção, para vincular o
        pacote (SPSPkg) e o artigo (Article) da coleção

        Não altera o registro existente; current_version é completado no
        registro do XML da coleção (ver PidProviderXML.add_collections)
        """
        if not (user and pid_provider_xml_id and collection):
            raise ValueError(
                f"CollectionPidV2.get_or_create requires user ({user}) and pid_provider_xml_id ({pid_provider_xml_id}) and collection ({collection})"
            )
        params = dict(pid_provider_xml_id=pid_provider_xml_id, collection=collection)
        try:
            return cls.objects.get(**params)
        except cls.DoesNotExist:
            try:
                with transaction.atomic():
                    return cls.objects.create(
                        creator=user,
                        pid_v2=pid_v2,
                        journal_acron=journal_acron,
                        **params,
                    )
            except IntegrityError:
                return cls.objects.get(**params)

    @classmethod
    def create(
        cls,
        user,
        pid_provider_xml,
        collection,
        pid_v2,
        journal_acron=None,
        current_version=None,
        xml_with_pre=None,
    ):
        try:
            obj = cls()
            obj.pid_v2 = pid_v2
            obj.journal_acron = journal_acron
            obj.creator = user
            obj.pid_provider_xml = pid_provider_xml
            obj.collection = collection
            obj.current_version = current_version
            obj.set_sps_pkg_name(raise_error=False, xml_with_pre=xml_with_pre)
            obj.save()
            return obj
        except IntegrityError:
            return cls.get(pid_provider_xml, collection)

    @classmethod
    @profile_classmethod
    def create_or_update(
        cls,
        user,
        pid_provider_xml,
        collection,
        pid_v2,
        journal_acron=None,
        current_version=None,
        xml_with_pre=None,
        obj=None,
    ):
        """
        xml_with_pre: XML de current_version já em memória (ver
        set_sps_pkg_name)
        obj: registro (pid_provider_xml, collection) já obtido, se existe
        """
        # journal_acron é o do XML, que pode não o informar
        if not (
            user and pid_provider_xml and collection and pid_v2 and current_version
        ):
            raise ValueError(
                f"CollectionPidV2.create_or_update requires user ({user}) and pid_provider_xml ({pid_provider_xml}) and collection ({collection}) and pid_v2 ({pid_v2}) and current_version ({current_version})"
            )
        try:
            obj = obj or cls.get(pid_provider_xml, collection)
            obj.pid_v2 = pid_v2
            obj.journal_acron = journal_acron
            obj.updated_by = user
            obj.current_version = current_version
            obj.set_sps_pkg_name(raise_error=False, xml_with_pre=xml_with_pre)
            obj.save()
            return obj
        except cls.DoesNotExist:
            return cls.create(
                user,
                pid_provider_xml,
                collection,
                pid_v2,
                journal_acron,
                current_version,
                xml_with_pre,
            )

    @staticmethod
    def get_current_version(pid_provider_xml, collection=None, collection_acron=None):
        """
        Retorna a versão atual do XML da coleção solicitada ou, se a coleção
        não foi fornecida, PidProviderXML.current_version (ver
        PidProviderXML.updates_current_version)

        Fallbacks:
          - sem coleção: na falta de PidProviderXML.current_version, a
            versão registrada mais recentemente em CollectionPidV2
          - com coleção: documento registrado antes de CollectionPidV2
            (nenhuma versão por coleção) usa PidProviderXML.current_version,
            até ser reprocessado
        """
        if not pid_provider_xml:
            return
        if not pid_provider_xml.pk:
            if collection or collection_acron:
                return
            return pid_provider_xml.current_version

        versions = pid_provider_xml.collection_pids_v2.filter(
            current_version__isnull=False
        ).select_related("current_version")

        if not collection and not collection_acron:
            if pid_provider_xml.current_version:
                return pid_provider_xml.current_version
            item = versions.order_by("-updated", "-created").first()
            return item and item.current_version

        if collection:
            item = versions.filter(collection=collection).first()
        else:
            item = versions.filter(collection__acron3=collection_acron).first()
        if item:
            return item.current_version
        if not versions.exists():
            # registrado antes de CollectionPidV2
            return pid_provider_xml.current_version
        return None

    @property
    def data(self):
        return {
            "pid_v2": self.pid_v2,
            "journal_acron": self.journal_acron,
            "collection_acron": self.collection and self.collection.acron3,
            "is_main": bool(
                self.collection and self.collection.is_national_journal_collection
            ),
        }


class PidProviderXMLManager(models.Manager):
    """
    Manager customizado: aplica select_related("current_version") em toda
    consulta de PidProviderXML.objects, evitando repetir esse select_related
    manualmente em cada classmethod (get_xml_with_pre, get_record_by_pid_v3,
    select_records, public_items, mark_items_as_invalid, get_by_pid_v3, etc).

    Nota: prefetch_related("collections") NÃO entra aqui de propósito —
    prefetch_related sempre dispara uma query extra, mesmo quando
    "collections" não é usado (ex.: em _is_registered_pid, que só faz
    .exists()). Por isso ele é aplicado pontualmente em get_queryset(),
    que é o método de listagem que de fato usa collection_list.
    """

    def get_queryset(self):
        return super().get_queryset().select_related("current_version")


class PidProviderXML(BasePidProviderXML, CommonControlField, ClusterableModel):
    """
    Tem responsabilidade de garantir a atribuição do PID da versão 3,
    armazenando dados chaves que garantem a identificação do XML
    """

    # registro técnico: o índice de referências do Wagtail (telas de uso do
    # admin) não se aplica e custa várias consultas a cada gravação
    wagtail_reference_index_ignore = True

    proc_status = models.CharField(
        _("processing status"),
        max_length=7,
        null=True,
        blank=True,
        choices=choices.PPXML_STATUS,
        default=choices.PPXML_STATUS_TODO,
    )
    issn_electronic = models.CharField(
        _("Electronic ISSN"), max_length=10, null=True, blank=True
    )
    issn_print = models.CharField(_("Print ISSN"), max_length=10, null=True, blank=True)
    pub_year = models.CharField(
        _("publication year"), max_length=4, null=True, blank=True
    )
    volume = models.CharField(_("volume"), max_length=16, null=True, blank=True)
    number = models.CharField(_("number"), max_length=16, null=True, blank=True)
    suppl = models.CharField(_("suppl"), max_length=16, null=True, blank=True)

    current_version = models.ForeignKey(
        XMLVersion, on_delete=models.SET_NULL, null=True, blank=True
    )

    pkg_name = models.CharField(
        _("Package name"), max_length=100, null=True, blank=True
    )
    v3 = models.CharField(_("v3"), max_length=23, null=True, blank=True)
    v2 = models.CharField(_("v2"), max_length=24, null=True, blank=True)
    aop_pid = models.CharField(_("AOP PID"), max_length=64, null=True, blank=True)

    elocation_id = models.CharField(
        _("elocation id"), max_length=64, null=True, blank=True
    )
    fpage = models.CharField(_("fpage"), max_length=20, null=True, blank=True)
    fpage_seq = models.CharField(_("fpage_seq"), max_length=8, null=True, blank=True)
    lpage = models.CharField(_("lpage"), max_length=20, null=True, blank=True)
    article_pub_year = models.CharField(
        _("Document Publication Year"), max_length=4, null=True, blank=True
    )
    main_doi = models.CharField(_("DOI"), max_length=255, null=True, blank=True)

    z_surnames = models.CharField(_("surnames"), max_length=64, null=True, blank=True)
    z_collab = models.CharField(_("collab"), max_length=64, null=True, blank=True)
    z_links = models.CharField(_("links"), max_length=64, null=True, blank=True)

    # NOTA: a partir de então body_fragment_fingerprint (hash 300 chars), não mais
    # z_partial_body (hash do primeiro parágrafo que apresentou muita ambiguidade).
    # Registros antigos mantêm o valor legado;
    # a query de match (article_data_query) compara com ambos os
    # candidatos para cobrir os dois formatos sem exigir backfill.
    z_partial_body = models.CharField(
        _("partial_body"), max_length=64, null=True, blank=True
    )
    # data de atualização / criação do registro fonte
    origin_date = models.CharField(
        _("Origin date"), max_length=10, null=True, blank=True
    )
    # data de primeira publicação no site
    # evita que artigos WIP fique disponíveis antes de estarem públicos
    available_since = models.CharField(
        _("Available since"), max_length=10, null=True, blank=True
    )
    other_pid_count = models.PositiveIntegerField(default=0)
    registered_in_core = models.BooleanField(default=False)
    collections = models.ManyToManyField(Collection, blank=True)

    # dados legíveis para facilitar a análise
    readable_data = models.JSONField(_("Readable data"), null=True, blank=True)

    objects = PidProviderXMLManager()

    base_form_class = CoreAdminModelForm

    panel_a = [
        FieldPanel("proc_status"),
        FieldPanel("issn_electronic", read_only=True),
        FieldPanel("issn_print", read_only=True),
        FieldPanel("pub_year", read_only=True),
        FieldPanel("pkg_name", read_only=True),
        FieldPanel("main_doi", read_only=True),
        FieldPanel("v3", read_only=True),
        FieldPanel("v2", read_only=True),
        FieldPanel("aop_pid", read_only=True),
        FieldPanel("available_since", read_only=True),
        FieldPanel("registered_in_core", read_only=True),
    ]
    panel_b = [
        AutocompletePanel("current_version", read_only=True),
        InlinePanel("other_pid", label=_("Other PID")),
        InlinePanel("collection_pids_v2", label=_("PID v2 by collection")),
    ]
    panel_c = [
        FieldPanel("z_surnames", read_only=True),
        FieldPanel("z_collab", read_only=True),
        FieldPanel("z_links", read_only=True),
        FieldPanel("z_partial_body", read_only=True),
        FieldPanel("readable_data", widget=ReadOnlyPrettyJSONWidget(), read_only=True),
    ]

    edit_handler = TabbedInterface(
        [
            ObjectList(panel_a, heading=_("Identification")),
            ObjectList(panel_b, heading=_("Other PIDs")),
            ObjectList(panel_c, heading=_("Data")),
        ]
    )

    class Meta:
        ordering = ["-updated", "-created", "pkg_name"]
        indexes = [
            # === ID unicos ===
            models.Index(fields=["pkg_name"]),
            models.Index(fields=["v3"]),
            models.Index(fields=["v2"]),
            models.Index(
                fields=["aop_pid"],
                condition=Q(aop_pid__isnull=False),
                name="ppx_aop_pid",
            ),
            models.Index(
                fields=["main_doi"],
                condition=Q(main_doi__isnull=False),
                name="ppx_main_doi",
            ),
            # === journal ===
            models.Index(
                fields=["issn_electronic"],
                condition=Q(issn_electronic__isnull=False),
                name="ppx_issn_electronic",
            ),
            models.Index(
                fields=["issn_print"],
                condition=Q(issn_print__isnull=False),
                name="ppx_issn_print",
            ),
            # === authors ===
            models.Index(
                fields=["z_surnames"],
                condition=Q(z_surnames__isnull=False),
                name="ppx_z_surnames",
            ),
            models.Index(
                fields=["z_collab"],
                condition=Q(z_collab__isnull=False),
                name="ppx_z_collab",
            ),
            # Para queries com datas
            models.Index(fields=["-updated"]),
            models.Index(fields=["-created"]),
            # === Operacionais ===
            models.Index(fields=["proc_status"]),
            models.Index(fields=["registered_in_core"]),
            models.Index(fields=["available_since", "-updated"]),
            # === Compostos ===
            models.Index(
                fields=["issn_electronic", "elocation_id"],
                condition=Q(issn_electronic__isnull=False, elocation_id__isnull=False),
                name="ppx_elocation_id",
            ),
            models.Index(
                fields=["issn_electronic", "pub_year", "volume", "number", "suppl"],
                condition=Q(issn_electronic__isnull=False),
                name="ppx_eissue",
            ),
            models.Index(
                fields=["issn_print", "pub_year", "volume", "number", "suppl"],
                condition=Q(issn_print__isnull=False),
                name="ppx_pissue",
            ),
            models.Index(
                fields=["fpage", "fpage_seq", "lpage"],
                condition=Q(fpage__isnull=False),
                name="ppx_fpage",
            ),
            # Para otimizar queries com current_version
            models.Index(fields=["current_version"]),
        ]

    def __str__(self):
        return f"{self.pkg_name} {self.v3}"

    @property
    def collection_list(self):
        return "|".join(c.acron3 for c in self.collections.all())

    @classmethod
    def get_queryset(
        cls,
        issn_list=None,
        from_pub_year=None,
        until_pub_year=None,
        from_updated_date=None,
        until_updated_date=None,
        proc_status_list=None,
        params=None,
    ):
        params = params or {}

        q = Q()
        if issn_list:
            q = Q(issn_print__in=issn_list) | Q(issn_electronic__in=issn_list)
        if from_updated_date:
            params["updated__gte"] = from_updated_date
        if until_updated_date:
            params["updated__lte"] = until_updated_date
        if from_pub_year:
            params["pub_year__gte"] = from_pub_year
        if until_pub_year:
            params["pub_year__lte"] = until_pub_year
        if proc_status_list:
            params["proc_status__in"] = proc_status_list
        # select_related("current_version") já vem do manager;
        # prefetch_related("collections") é aplicado aqui pois este método
        # é usado em listagens que iteram collection_list.
        return cls.objects.prefetch_related("collections").filter(q, **params)

    @classmethod
    def delete_queryset(cls, qs):
        """
        Apaga os registros e os dados que só existem por causa deles

        PidProviderXMLRegistration é mantido, sem o vínculo, como histórico.
        Artigos: ver pid_provider.record_elimination
        """
        FixPidV2.objects.filter(pid_provider_xml__in=qs).delete()
        OtherPid.objects.filter(pid_provider_xml__in=qs).delete()
        CollectionPidV2.objects.filter(pid_provider_xml__in=qs).delete()
        XMLVersion.objects.filter(pid_provider_xml__in=qs).delete()
        qs.delete()

    @classmethod
    @profile_classmethod
    def public_items(cls, from_date):
        now = datetime.utcnow().isoformat()[:10]
        # select_related("current_version") já vem do manager
        # documento pode ter somente a versão de uma coleção
        # (ver CollectionPidV2.get_current_version)
        return (
            cls.objects.filter(
                (Q(available_since__isnull=True) | Q(available_since__lte=now))
                & (Q(created__gte=from_date) | Q(updated__gte=from_date))
                & (
                    Q(current_version__isnull=False)
                    | Q(collection_pids_v2__current_version__isnull=False)
                ),
                v3__isnull=False,
            )
            .distinct()
            .iterator()
        )

    @property
    def created_updated(self):
        return self.updated or self.created

    @property
    def collection_pids_v2_data(self):
        return [
            item.data for item in self.collection_pids_v2.select_related("collection")
        ]

    @property
    def pid_v2_list(self):
        """
        Retorna os pids v2 do documento: self.v2 seguido
        dos pids v2 do documento nas demais coleções
        """
        items = [self.v2]
        if self.pk:
            items.extend(self.collection_pids_v2.values_list("pid_v2", flat=True))
        return list(dict.fromkeys(item for item in items if item))

    @property
    @profile_property
    def data(self):
        _data = {
            "v3": self.v3,
            "v2": self.v2,
            "aop_pid": self.aop_pid,
            "pkg_name": self.pkg_name,
            "registered_in_core": self.registered_in_core,
            "ppx_id": self.id,
            "collection_pids_v2": self.collection_pids_v2_data,
        }
        _data["registered_data"] = self.get_readable_data()
        _data.update(self.record_status)
        return _data

    @property
    def record_status(self):
        """Retorna os timestamps e o estado do registro ('created' ou 'updated').
        Calcula a variação entre `created` e `updated` para definir o estado de
        persistência. Utilizado para direcionar o código HTTP de resposta:
        - 'created' -> 201 Created
        - 'updated' -> 200 OK ou 204 No Content
        Returns:
            dict: Dicionário com `created`, `updated` em ISO 8601 e `record_status`.
        """
        d = {}
        if self.created:
            d["created"] = self.created.isoformat()
            d["record_status"] = "created"
            if self.updated:
                d["updated"] = self.updated.isoformat()
                if (self.updated - self.created).total_seconds() > 1:
                    d["record_status"] = "updated"
        return d

    @classmethod
    @profile_classmethod
    def get_xml_with_pre(cls, v3, collection=None, collection_acron=None):
        """
        Retorna o XML da versão atual da coleção ou, sem a coleção, o de
        current_version
        (ver CollectionPidV2.get_current_version)
        """
        try:
            # select_related("current_version") já vem do manager
            return (
                cls.objects.get(v3=v3)
                .get_current_version(collection, collection_acron)
                .xml_with_pre
            )
        except cls.DoesNotExist:
            return None
        except Exception:
            return None

    @property
    @profile_property
    def xml_with_pre(self):
        try:
            # current_version ou, na falta, a versão mais recente
            # (ver get_current_version)
            return self.get_current_version().xml_with_pre
        except Exception as e:
            logging.exception(e)
            if self.proc_status != choices.PPXML_STATUS_INVALID:
                self.proc_status = choices.PPXML_STATUS_INVALID
                self.save()
            logging.info(self.proc_status)
            return None

    @cached_property
    def is_aop(self):
        if self.volume:
            return False
        if self.number:
            return False
        return True

    def get_readable_data(self):
        readable_data = self.readable_data or {}
        changed = False
        if readable_data:
            try:
                readable_data.pop("partial_body")
                changed = True
            except KeyError:
                pass
        else:
            xml_with_pre = self.xml_with_pre
            if xml_with_pre:
                readable_data = fix_get_article_data(xml_with_pre)
                changed = True

        if not changed:
            return readable_data

        try:
            self.readable_data = readable_data
            self.save()
        except Exception as e:
            # ignora erro de atualização
            pass
        return readable_data

    @property
    def data_to_compare(self):
        data = {}
        readable = self.get_readable_data()
        if readable:
            titles = readable.get("article_titles")
            body_fragment = readable.get("body_fragment")
            surnames = readable.get("surnames")
            if titles:
                data["article_titles"] = titles
            if body_fragment:
                data["body_fragment"] = body_fragment
            if surnames:
                data["surnames"] = surnames
        else:
            # caso xml esteja ilegível
            # usar pid_v2 para reduzir a disambiguidade, pois sem
            # article_titles, body_fragment, surnames pode ser insuficiente
            # lista, pois o documento pode ter pid v2 diferente em cada coleção
            data["pid_v2"] = self.pid_v2_list or None
        data.update(
            {
                "z_surnames": self.z_surnames,
                "z_collab": self.z_collab,
                "z_links": self.z_links,
                "body_fragment_fingerprint": self.z_partial_body,
            }
        )
        return data

    @classmethod
    @profile_classmethod
    def register(
        cls,
        xml_with_pre,
        filename,
        user,
        origin_date=None,
        force_update=None,
        is_published=False,
        available_since=None,
        origin=None,
        registered_in_core=None,
        auto_solve_pid_conflict=True,
    ):
        """
        Registra documento XML no sistema de PIDs, retornando PIDs v3, v2 e aop_pid.

        Parameters
        ----------
        xml_with_pre : XMLWithPre
            Dados XML preprocessados
        filename : str
            Nome do arquivo XML
        user : User
            Usuário responsável pelo registro
        origin_date : datetime, optional
            Data de origem do documento
        force_update : bool, optional
            Força atualização mesmo sem alterações
        is_published : bool, default False
            Status de publicação
        available_since : datetime, optional
            Data de disponibilização
        origin : str, optional
            Origem do documento
        registered_in_core : bool, optional
            Se já registrado no sistema core
        auto_solve_pid_conflict : bool, default False
            Resolve conflitos de PID automaticamente

        Returns
        -------
        dict
            Sucesso: {"v3", "v2", "aop_pid", "xml_uri", "article", "created",
                     "updated", "xml_changed", "record_status"}
            Erro: {"error_type", "error_message", "id", "filename"}

        Raises
        ------
        QueryDocumentMultipleObjectsReturnedError
            Múltiplos documentos encontrados
        RequiredPublicationYearErrorToGetPidProviderXMLError
            Ano de publicação obrigatório ausente
        RequiredISSNErrorToGetPidProviderXMLError
            ISSN obrigatório ausente
        NotEnoughParametersToGetPidProviderXMLError
            Parâmetros insuficientes para identificar documento

        Notes
        -----
        Gravação em `PidProviderXMLRegistration`: por padrão, só ocorre se houver
        erro (`error_type`) ou ambiguidade (`matched_items`), prevenindo inchaço
        da tabela em fluxos limpos. Esse comportamento pode ser alterado no
        Wagtail Admin em Configurações > Pid Provider Setting (`record_all_registration_events`).
        """
        try:
            # outputs
            response = {}
            registered = None
            event_status = None
            error_type = None
            select_record_response = None

            # inputs
            pkg_name = filename
            input_data = None
            xml_adapter_data = None

            input_data = fix_xml_with_pre_data(xml_with_pre)
            # xml_with_pre.collection já completada (ver BasePidProvider);
            # o XML representa somente o documento desta coleção
            if not xml_with_pre.collection:
                raise exceptions.RequiredCollectionErrorToGetPidProviderXMLError(
                    "Unable to identify collection from XML. Please provide collection_acron or ensure XML has valid collection information."
                )
            collection = cls.get_xml_collection(xml_with_pre)
            if not collection:
                raise exceptions.XMLCollectionNotFoundErrorToGetPidProviderXMLError(
                    f"Collection not found: {xml_with_pre.collection}"
                )

            # fragmento do corpo etc.: calculados uma vez (ver _add_data)
            readable_data = fix_get_article_data(xml_with_pre)
            input_data.update(readable_data)
            input_data["origin"] = origin
            response["input_data"] = input_data

            # adaptador do xml with pre
            xml_adapter = xml_sps_adapter.PidProviderXMLAdapter(xml_with_pre)
            xml_adapter_data = xml_adapter.data
            response["xml_adapter_data"] = xml_adapter_data

            # consulta se documento já está registrado
            try:
                records = cls.select_records(xml_adapter)
                select_record_response = select_record(xml_adapter, records)
                # retira o objeto PidProviderXML (não serializável em JSON)
                # antes de select_record_response entrar em response
                registered = select_record_response.pop("registered", None)
                if select_record_response.get("multiple_matched_items"):
                    raise cls.MultipleObjectsReturned
                matched_items = select_record_response.get("matched_items")
                unmatched_items = select_record_response.get("unmatched_items")
                if matched_items or unmatched_items:
                    response["select_record_response"] = select_record_response
                if not registered:
                    raise cls.DoesNotExist
                event_status = "updated"
            except cls.DoesNotExist as exc:
                registered = None
                event_status = "created"
            except cls.MultipleObjectsReturned as exc:
                registered = None
                event_status = "multiple"
                response["select_record_response"] = select_record_response
                raise exceptions.QueryDocumentMultipleObjectsReturnedError(exc)
            except exceptions.UnmatchedPidProviderXMLError as exc:
                event_status = "unmatched"
                response["select_record_response"] = select_record_response
                raise
            except (
                exceptions.RequiredPublicationYearErrorToGetPidProviderXMLError,
                exceptions.RequiredISSNErrorToGetPidProviderXMLError,
                exceptions.NotEnoughParametersToGetPidProviderXMLError,
            ) as exc:
                event_status = "bad_request"
                raise exc

            # valida os PIDs do XML
            # - não podem ter conflito com outros registros
            # - identifica mudança
            try:
                response["xml_changed"] = cls.complete_missing_xml_pids(
                    xml_adapter, registered, auto_solve_pid_conflict
                )
            except PidProviderXMLPidV3ConflictError as exc:
                event_status = "conflict"
                raise exc
            # analisa se continua o registro
            try:
                PidProviderXML.is_updated(
                    xml_with_pre,
                    registered,
                    force_update,
                    origin_date,
                    registered_in_core,
                    collection,
                )
                # evita registro parcial (ex.: PidProviderXML.v2
                # gravado sem o CollectionPidV2) em caso de falha
                with transaction.atomic():
                    registered = cls._save(
                        registered,
                        xml_adapter,
                        user,
                        origin_date,
                        available_since,
                        registered_in_core,
                        collection,
                        readable_data,
                    )
                # data to return
                response.update(registered.data)
                # garante que o valor de v2 seja o da entrada, da coleção processada, e não PidProviderXML.v2 (que pode ser diferente)
                response["v2"] = xml_with_pre.v2
            except exceptions.ForbiddenPidProviderXMLRegistrationError:
                event_status = "forbidden"
                raise
            except exceptions.SkipSavePidProviderXML:
                event_status = "skipped"
                response["skipped"] = True
                response.update(registered.data)
                # garante que o valor de v2 seja o da entrada, da coleção processada, e não PidProviderXML.v2 (que pode ser diferente)
                response["v2"] = xml_with_pre.v2
                # do not raise
        except Exception as exc:
            event_status = event_status or "error"
            exc_type, exc_value, exc_traceback = sys.exc_info()
            error_type = str(type(exc))
            response.update(
                {
                    "error_msg": str(exc),
                    "error_type": error_type,
                    "traceback": traceback.format_exc(),
                }
            )
        finally:
            response["event_status"] = event_status
            select_record_response = select_record_response or {}
            select_records = select_record_response.get(
                "matched_items"
            ) or select_record_response.get("unmatched_items")
            # consulta a configuração somente se o evento não exige gravação
            if (
                error_type
                or select_records
                or PidProviderSetting.load().record_all_registration_events
            ):
                PidProviderXMLRegistration.record(
                    user=user,
                    pid_provider_xml=registered,
                    pkg_name=pkg_name,
                    event_status=event_status,
                    detail=response,
                )
        return response

    @classmethod
    @profile_classmethod
    def complete_missing_xml_pids(
        cls, xml_adapter, registered, auto_solve_pid_conflict
    ):
        xml_changed = {}
        xml_with_pre = xml_adapter.xml_with_pre

        if xml_with_pre.v3:
            cls.is_valid_pid_len(xml_with_pre.v3, "pid_v3")
        if xml_with_pre.v2:
            cls.is_valid_pid_len(xml_with_pre.v2, "pid_v2")
        if xml_with_pre.aop_pid:
            cls.is_valid_pid_len(xml_with_pre.aop_pid, "aop_pid")

        valid_pid = cls.get_valid_pid_v3(
            xml_adapter,
            registered_pid=registered and registered.v3,
            auto_solve_pid_conflict=auto_solve_pid_conflict,
        )
        if valid_pid != xml_with_pre.v3:
            xml_with_pre.v3 = valid_pid
            xml_changed["pid_v3"] = valid_pid

        if registered:
            if not xml_with_pre.v2:
                # pid v2 da coleção do XML, não necessariamente
                # PidProviderXML.v2 (ver get_pid_v2)
                registered_v2 = registered.get_pid_v2(xml_with_pre.collection)
                if registered_v2:
                    xml_with_pre.v2 = registered_v2
                    xml_changed["pid_v2"] = registered_v2
            if not xml_with_pre.aop_pid and registered.aop_pid:
                xml_with_pre.aop_pid = registered.aop_pid
                xml_changed["aop_pid"] = registered.aop_pid
        return xml_changed

    @classmethod
    @profile_classmethod
    def get_valid_pid_v3(
        cls, xml_adapter, registered_pid, auto_solve_pid_conflict=False
    ):
        # Se XML PID foi fornecido e é diferente do registrado:
        xml_pid = xml_adapter.v3
        if xml_pid and xml_pid != registered_pid:
            # Verifica se o XML PID já está em uso por outro documento.
            try:
                # verificar se xml_adapter.v3 pertence a outro xml
                cls.get_record_by_pid_v3(xml_adapter)
                # pertence a xml_adapter
                return xml_pid
            except cls.DoesNotExist:
                # não pertence a nenhum xml
                return xml_pid
            except PidProviderXMLPidV3ConflictError:
                # pertence a um xml diferente de xml_adapter
                if not auto_solve_pid_conflict:
                    # rejeita o uso deste pid
                    raise
                # ignora
        # XML PID não fornecido, ou igual ao registrado
        # ou em conflito sem exceção
        # retorna o PID registrado ou gera um novo.
        return registered_pid or cls._get_unique_v3()

    @classmethod
    @profile_classmethod
    def _save(
        cls,
        registered,
        xml_adapter,
        user,
        origin_date=None,
        available_since=None,
        registered_in_core=None,
        collection=None,
        readable_data=None,
    ):
        if registered:
            registered_changed = registered.check_registered_pids_changed(
                xml_adapter.xml_with_pre
            )
            registered.updated_by = user
        else:
            registered = cls()
            registered.creator = user
            registered_changed = None

        registered.proc_status = choices.PPXML_STATUS_TODO
        registered._add_dates(xml_adapter, origin_date, available_since)
        registered._add_data(xml_adapter, registered_in_core, readable_data)
        registered._add_journal(xml_adapter)
        registered._add_issue(xml_adapter)
        registered.save()

        if registered_changed:
            registered._add_other_pid(registered_changed, user)

        registered.add_collections(user, xml_adapter, collection)
        return registered

    @staticmethod
    def get_xml_collection(xml_with_pre):
        """
        Coleção do XML (xml_with_pre.collection); o XML representa somente
        o documento desta coleção
        """
        if not xml_with_pre.collection:
            return None
        return Collection.objects.filter(acron3=xml_with_pre.collection).first()

    def get_current_version(self, collection=None, collection_acron=None):
        """
        Retorna a versão atual do XML da coleção ou, sem a coleção,
        current_version
        (ver CollectionPidV2.get_current_version)
        """
        return CollectionPidV2.get_current_version(self, collection, collection_acron)

    def get_pid_v2(self, collection_acron=None):
        """
        Retorna o pid v2 do documento na coleção ou, na falta da coleção,
        self.v2

        Documento registrado antes de CollectionPidV2: self.v2 é de uma
        coleção desconhecida, então é retornado se não pertence a outra
        coleção
        """
        if not collection_acron or not self.pk:
            return self.v2
        pids_v2 = dict(
            self.collection_pids_v2.values_list("collection__acron3", "pid_v2")
        )
        if pids_v2.get(collection_acron):
            return pids_v2[collection_acron]
        if self.v2 not in pids_v2.values():
            return self.v2
        return None

    def get_reasons_to_update(self, xml_with_pre, collection):
        """
        Motivos para registrar novamente um XML idêntico ao registrado:
        dados da coleção do XML incompletos ou divergentes, por exemplo, de
        documentos registrados antes de CollectionPidV2

        Considera somente a coleção do XML (collection, a de
        xml_with_pre.collection): o XML de uma coleção não completa os
        dados de outra

        Returns
        -------
        list of str
            vazia se não há o que completar
        """
        if not self.pk or not collection:
            return []

        reasons = []
        if not self.collections.filter(id=collection.id).exists():
            reasons.append("missing_xml_collection")

        item = self.collection_pids_v2.filter(
            collection=collection,
            current_version__isnull=False,
        ).first()
        if item and xml_with_pre.v2 and item.pid_v2 != xml_with_pre.v2:
            reasons.append("collection_pid_v2_differs")

        # PidProviderXML.v2 e .current_version não podem estar vazios
        # (ver updates_current_version)
        if xml_with_pre.v2 and not self.v2:
            reasons.append("missing_v2")
        if not self.current_version_id:
            reasons.append("missing_current_version")
        if (
            item
            and self.updates_current_version(collection)
            and (
                self.current_version_id != item.current_version_id
                or (xml_with_pre.v2 and self.v2 != xml_with_pre.v2)
            )
        ):
            reasons.append("current_version_differs")
        return reasons

    def updates_current_version(self, collection):
        """
        Indica se o XML da coleção atualiza PidProviderXML.v2 e
        PidProviderXML.current_version:
          - documento em uma única coleção: esta coleção, seja nacional,
            temática ou independente
          - documento em mais de uma coleção: a coleção nacional
            (Collection.is_national_journal_collection)

        Fora destes casos, o XML somente os completa, se vazios
        """
        if not collection:
            return False
        if collection.is_national_journal_collection:
            return True
        if not self.pk:
            return True
        # única: nenhuma versão registrada de outra coleção
        return not (
            self.collection_pids_v2.filter(current_version__isnull=False)
            .exclude(collection=collection)
            .exists()
        )

    def add_collections(self, user, xml_adapter, collection):
        """
        Adiciona a coleção do XML (collection, a de xml_with_pre.collection)
        e registra o pid v2 e a versão do XML desta coleção (CollectionPidV2)

        Trabalha somente com a coleção do XML: os dados das demais coleções
        do documento são atualizados quando o XML delas for registrado

        PidProviderXML.v2 e PidProviderXML.current_version nunca ficam
        vazios (ver updates_current_version):
          - documento em uma única coleção: o XML dela os atualiza
          - documento em mais de uma coleção: o XML da coleção nacional os
            atualiza; o das demais somente os completa, se vazios

        Para obter a versão / pid v2 de uma coleção, usar CollectionPidV2
        (ver get_current_version)
        """
        xml_with_pre = xml_adapter.xml_with_pre

        version = None
        updates_current_version = False
        if collection:
            self.collections.add(collection)
            updates_current_version = self.updates_current_version(collection)
            # registro da coleção: obtido uma vez (ver create_or_update)
            collection_pid_v2 = self.collection_pids_v2.filter(
                collection=collection
            ).first()
            version = XMLVersion.get_or_create(user, self, xml_with_pre)
            CollectionPidV2.create_or_update(
                user,
                self,
                collection,
                xml_with_pre.v2,
                # o XML é o da coleção: o acrônimo do periódico é o do XML
                journal_acron=xml_with_pre.journal_acron,
                current_version=version,
                xml_with_pre=xml_with_pre,
                obj=collection_pid_v2,
            )

        changed = False
        if xml_with_pre.v2 and (updates_current_version or not self.v2):
            self.v2 = xml_with_pre.v2
            changed = True
        if updates_current_version or not self.current_version_id:
            self.current_version = version or XMLVersion.get_or_create(
                user, self, xml_with_pre
            )
            changed = True
        if changed:
            self.save()

    @staticmethod
    def is_updated(
        xml_with_pre,
        registered,
        force_update,
        origin_date,
        registered_in_core,
        collection=None,
    ):
        """
        XML é versão AOP, mas
        documento está registrado com versão VoR (fascículo),
        então, recusar o registro,
        pois está tentando registrar uma versão desatualizada

        XML idêntico ao registrado não é registrado novamente, exceto se
        os dados da coleção do XML estão incompletos ou divergentes
        (ver get_reasons_to_update; requer collection)
        """
        if force_update:
            logging.info(f"Do not skip update: force_update")
            return

        if not registered:
            logging.info(f"Do not skip update: not registered")
            return

        if registered_in_core and not registered.registered_in_core:
            logging.info(
                f"Do not skip update: need to update registered.registered_in_core=True"
            )
            return

        if not registered.readable_data:
            return

        # verifica se é necessário atualizar
        # compara com a versão da mesma coleção
        if registered.is_equal_to(xml_with_pre, xml_with_pre.collection):
            reasons = (
                registered.get_reasons_to_update(xml_with_pre, collection)
                if collection
                else None
            )
            if reasons:
                # XML igual ao registrado, mas dados por coleção incompletos
                logging.info(f"Do not skip update: equal, but {reasons}")
                return
            # XML fornecido é igual ao registrado, não precisa continuar
            logging.info(f"Skip update: equal")
            raise exceptions.SkipSavePidProviderXML

        if xml_with_pre.is_aop and registered and not registered.is_aop:
            logging.info(f"Skip update: forbidden")
            raise exceptions.ForbiddenPidProviderXMLRegistrationError(
                _(
                    "The XML content is an ahead of print version "
                    "but the document {} is already published in an issue"
                ).format(registered)
            )

        if (
            origin_date
            and registered.origin_date
            and registered.origin_date > origin_date
        ):
            raise exceptions.SkipSavePidProviderXML

    @profile_method
    def is_equal_to(self, xml_with_pre, collection_acron=None):
        return CollectionPidV2.is_equal_to(self, xml_with_pre, collection_acron)

    @classmethod
    @profile_classmethod
    def select_records(cls, xml_adapter):
        """
        Gera pares (label, lista_de_candidatos), da estratégia mais
        rápida (chaves, artificiais) para a mais custosa (dados do
        artigo, o critério essencial de identidade — quem de fato
        decide é select_record). Generator: uma branch só é montada e
        avaliada se a anterior não resolver.
        """
        qbuilder = QueryBuilderPidProviderXML(xml_adapter)
        qbuilder.validate_input_data()

        # select_related("current_version") já vem do manager
        objects = cls.objects.all()

        # 1) busca por v3, v2, aop_pid, DOI
        identifier_queries = qbuilder.identifier_queries
        # distinct: identifier_queries inclui busca por collection_pids_v2
        yield "ids", (
            list(objects.filter(identifier_queries).distinct())
            if identifier_queries != Q()
            else []
        )

        selected_journal = objects.filter(qbuilder.issn_query)
        # 2) busca exata com journal + issue + dados do artigo
        yield (
            "journal-issue-article-strict",
            list(
                selected_journal.filter(
                    qbuilder.get_article_data_query(issue=True, flexible=False)
                    | qbuilder.get_article_data_query(issue=False, flexible=False)
                )
            ),
        )

        # 3) busca flexível com journal + issue + dados do artigo
        yield (
            "journal-issue-article-flexible",
            list(
                selected_journal.filter(
                    qbuilder.get_article_data_query(issue=True, flexible=True)
                    | qbuilder.get_article_data_query(issue=False, flexible=True)
                )
            ),
        )

    @classmethod
    @profile_classmethod
    def get_record_by_pid_v3(cls, xml_adapter):
        # tenta procurar pelo pid_v3
        if not xml_adapter.v3:
            raise ValueError("get_record_by_pid_v3: XML has not pid v3")
        xml_pid_v3 = xml_adapter.v3
        # select_related("current_version") já vem do manager
        results = cls.objects.filter(v3=xml_pid_v3)

        if not results.exists():
            # pid v3 é inédito
            raise cls.DoesNotExist

        xml_adapter_data_to_compare = fix_get_data_to_compare(xml_adapter)
        result = get_best_match(results, xml_adapter_data_to_compare)

        registered = result.get("registered")
        if not registered:
            raise PidProviderXMLPidV3ConflictError(
                _("{} do not belong to {}. Result: {}").format(
                    xml_pid_v3,
                    xml_adapter_data_to_compare,
                    result,
                )
            )
        return registered

    @profile_method
    def _add_data(self, xml_adapter, registered_in_core, readable_data=None):
        self.registered_in_core = bool(registered_in_core)

        self.pkg_name = xml_adapter.sps_pkg_name
        self.article_pub_year = xml_adapter.article_pub_year
        self.v3 = xml_adapter.v3
        self.aop_pid = xml_adapter.aop_pid

        self.fpage = xml_adapter.fpage
        self.fpage_seq = xml_adapter.fpage_seq
        self.lpage = xml_adapter.lpage

        self.main_doi = xml_adapter.main_doi
        self.elocation_id = xml_adapter.elocation_id

        self.z_surnames = xml_adapter.z_surnames
        self.z_collab = xml_adapter.z_collab
        self.z_links = xml_adapter.z_links
        self.z_partial_body = xml_adapter.xml_with_pre.body_fragment_fingerprint

        self.readable_data = readable_data or fix_get_article_data(
            xml_adapter.xml_with_pre
        )

    @profile_method
    def _add_dates(self, xml_adapter, origin_date, available_since):
        # evita que artigos WIP fique disponíveis antes de estarem públicos
        try:
            # Usa get_complete_publication_date para evitar logs de erro do
            # packtools quando a data de publicação no XML é incompleta
            # (ex.: <pub-date> apenas com <year> e <season>, sem mes/dia).
            # Mesmo padrão adotado em proc/models.py e package/models.py.
            self.available_since = available_since or (
                xml_adapter.xml_with_pre.get_complete_publication_date()
            )
        except Exception as e:
            # packtools error
            self.available_since = origin_date
        self.origin_date = origin_date

    @profile_method
    def _add_journal(self, xml_adapter):
        self.issn_electronic = xml_adapter.journal_issn_electronic
        self.issn_print = xml_adapter.journal_issn_print

    @profile_method
    def _add_issue(self, xml_adapter):
        self.volume = zero_to_none(xml_adapter.volume)
        self.number = zero_to_none(xml_adapter.number)
        self.suppl = xml_adapter.suppl
        self.pub_year = xml_adapter.pub_year or xml_adapter.article_pub_year

    @profile_method
    def _add_current_version(self, xml_with_pre, user, delete=False):
        """
        Registra a versão do XML

        Registra a versão como versão atual do documento
        (self.current_version; ver updates_current_version)
        """
        if delete:
            try:
                self.current_version.delete()
            except Exception as e:
                pass

        self.current_version = XMLVersion.get_or_create(user, self, xml_with_pre)
        self.save()

    @profile_method
    def check_registered_pids_changed(self, xml_with_pre, ignore_v2=False):
        registered_changed = []
        collection_acron = xml_with_pre.collection
        # registro da coleção do XML: uma única consulta, com a versão
        item = (
            collection_acron
            and self.collection_pids_v2.filter(collection__acron3=collection_acron)
            .select_related("current_version")
            .first()
        )

        def get_current_version():
            # versão da coleção do XML (ver CollectionPidV2.get_current_version)
            # obtida somente se necessária
            if item and item.current_version_id:
                return item.current_version
            return self.get_current_version(collection_acron=collection_acron)

        if self.v3 != xml_with_pre.v3:
            registered_changed.append(
                {
                    "pid_type": "pid_v3",
                    "pid_in_xml": xml_with_pre.v3,
                    "version": get_current_version(),
                    "registered": self.v3,
                }
            )
        if item and not ignore_v2 and item.pid_v2 != xml_with_pre.v2:
            registered_changed.append(
                {
                    "pid_type": "pid_v2",
                    "pid_in_xml": xml_with_pre.v2,
                    "version": item.current_version,
                    "registered": item.pid_v2,
                }
            )

        if self.aop_pid != xml_with_pre.aop_pid:
            registered_changed.append(
                {
                    "pid_type": "aop_pid",
                    "pid_in_xml": xml_with_pre.aop_pid,
                    "version": get_current_version(),
                    "registered": self.aop_pid,
                }
            )
        return registered_changed

    @profile_method
    def _add_other_pid(self, registered_changed, user):
        if not registered_changed:
            return
        for change_args in registered_changed:
            change_args["pid_in_xml"] = change_args.pop("registered")
            change_args["user"] = user
            change_args["pid_provider_xml"] = self
            OtherPid.get_or_create(**change_args)
        self.other_pid_count = self.other_pid.count()
        self.save(update_fields=["other_pid_count"])

    @classmethod
    @profile_classmethod
    def _get_unique_v3(cls):
        """
        Generate v3 and return it only if it is new

        Returns
        -------
            str
        """
        while True:
            generated = v3_gen.generates()
            if not cls._is_registered_pid(v3=generated):
                return generated

    @classmethod
    @profile_classmethod
    def _is_registered_pid(cls, v2=None, v3=None, aop_pid=None):
        if v3:
            qs = Q(v3=v3) | Q(other_pid__pid_in_xml=v3)
        elif v2:
            qs = (
                Q(v2=v2)
                | Q(other_pid__pid_in_xml=v2)
                | Q(collection_pids_v2__pid_v2=v2)
            )
        elif aop_pid:
            qs = Q(v2=aop_pid) | Q(other_pid__pid_in_xml=aop_pid) | Q(aop_pid=aop_pid)
        else:
            return None
        return cls.objects.filter(qs).exists()

    @staticmethod
    @profile_staticmethod
    def is_valid_pid_len(value, pid_type):
        if value and len(value) == 23:
            return True
        raise ValueError(f"Invalid {pid_type} length: {value}")

    @classmethod
    @profile_classmethod
    def is_registered(
        cls,
        xml_with_pre,
    ):
        """
        Verifica se há necessidade de registrar, se está registrado e é igual

        Parameters
        ----------
        xml_with_pre : XMLWithPre

        """
        try:
            select_record_response = None
            response = {}
            response["input_data"] = fix_xml_with_pre_data(xml_with_pre)

            xml_adapter = xml_sps_adapter.PidProviderXMLAdapter(xml_with_pre)
            response["xml_adapter_data"] = xml_adapter.data

            try:
                records = cls.select_records(xml_adapter)
                select_record_response = select_record(xml_adapter, records)
                # retira o objeto PidProviderXML (não serializável em JSON)
                # antes de select_record_response entrar em response
                registered = select_record_response.pop("registered", None)
                if select_record_response.get("multiple_matched_items"):
                    raise cls.MultipleObjectsReturned
                matched_items = select_record_response.get("matched_items")
                unmatched_items = select_record_response.get("unmatched_items")
                if matched_items or unmatched_items:
                    response["select_record_response"] = select_record_response
                if not registered:
                    raise cls.DoesNotExist
            except cls.DoesNotExist as exc:
                response.update(
                    {"filename": xml_with_pre.filename, "registered": False}
                )
                return response
            except cls.MultipleObjectsReturned as exc:
                response["select_record_response"] = select_record_response
                raise exceptions.QueryDocumentMultipleObjectsReturnedError(exc)
            except exceptions.UnmatchedPidProviderXMLError as exc:
                response["select_record_response"] = select_record_response
                raise
            except (
                exceptions.RequiredPublicationYearErrorToGetPidProviderXMLError,
                exceptions.RequiredISSNErrorToGetPidProviderXMLError,
                exceptions.NotEnoughParametersToGetPidProviderXMLError,
            ) as exc:
                raise exc
            response["registered"] = True
            response.update(registered.data)
            # pid v2 do XML de entrada (como em register), completado com o
            # registrado quando ausente (ver complete_missing_xml_pids)
            collection_acron = xml_with_pre.collection
            response["v2"] = xml_with_pre.v2 or registered.get_pid_v2(collection_acron)
            response["is_equal"] = registered.is_equal_to(
                xml_with_pre, collection_acron
            )
            if not registered.readable_data:
                response["is_equal"] = False
            if response["is_equal"]:
                # XML igual ao registrado, mas dados por coleção incompletos:
                # requer registro local (ver requester)
                # consulta as coleções somente se necessário
                collection = cls.get_xml_collection(xml_with_pre)
                reasons = (
                    registered.get_reasons_to_update(xml_with_pre, collection)
                    if collection
                    else None
                )
                if reasons:
                    response["is_equal"] = False
                    response["is_equal_xml"] = True
                    response["reasons_to_update"] = reasons
            return response
        except Exception as e:
            exc_type, exc_value, exc_traceback = sys.exc_info()
            response.update(
                {
                    "error_msg": str(e),
                    "error_type": str(type(e)),
                    "traceback": traceback.format_exc(),
                }
            )
            return response

    @classmethod
    def get_by_pid_v3(cls, pid_v3, partial_pid_v2=None, pid_v2=None):
        params = {}
        if pid_v3:
            params["v3"] = pid_v3
        if pid_v2:
            params["v2"] = pid_v2
        if partial_pid_v2:
            params["v2__contains"] = partial_pid_v2
        # select_related("current_version") já vem do manager
        try:
            return cls.objects.get(**params)
        except cls.MultipleObjectsReturned as e:
            return cls.objects.filter(**params).order_by("-updated").first()

    # OBSOLETO: o pid v2 é corrigido por coleção em proc.models.ArticleProc.fix_pid_v2
    @classmethod
    @profile_classmethod
    def fix_pid_v2(cls, user, pid_v3, correct_pid_v2):
        try:
            item = cls.get_by_pid_v3(pid_v3)
        except cls.DoesNotExist as e:
            raise cls.DoesNotExist(f"{e}: {pid_v3}")

        try:
            if correct_pid_v2 == item.v2:
                return item.data
            incorrect_pid_v2 = item.v2
            xml_with_pre = item.get_current_version().xml_with_pre
            xml_with_pre.v2 = correct_pid_v2
            item._add_current_version(xml_with_pre, user, delete=True)
            item.v2 = correct_pid_v2
            item.save()
            # a versão anterior foi apagada (current_version = NULL)
            # no registro da coleção do pid v2 corrigido
            if incorrect_pid_v2:
                for collection_pid_v2 in item.collection_pids_v2.filter(
                    pid_v2=incorrect_pid_v2
                ):
                    collection_pid_v2.pid_v2 = correct_pid_v2
                    collection_pid_v2.current_version = item.current_version
                    collection_pid_v2.updated_by = user
                    collection_pid_v2.save()
            return item.data
        except Exception as e:
            raise exceptions.PidProviderXMLFixPidV2Error(
                f"Unable to fix pid v2 for {item.v3} {e} {type(e)}"
            )

    @profile_method
    def mark_as_waiting(self):
        if self.proc_status != choices.PPXML_STATUS_WAIT:
            self.proc_status = choices.PPXML_STATUS_WAIT
            self.save()

    @profile_method
    def mark_as_done(self):
        if self.proc_status != choices.PPXML_STATUS_DONE:
            self.proc_status = choices.PPXML_STATUS_DONE
            self.save()

    @classmethod
    @profile_classmethod
    def mark_items_as_invalid(cls, issns):
        # select_related("current_version") já vem do manager
        # (necessário aqui pois o loop acessa item.xml_with_pre, que usa
        # self.get_current_version())
        items = cls.objects.filter(
            Q(issn_print__in=issns) | Q(issn_electronic__in=issns),
        )
        items_to_update = []
        for item in items.iterator():
            try:
                valid = bool(item.xml_with_pre)
            except Exception as e:
                valid = False
            if not valid:
                item.proc_status = choices.PPXML_STATUS_INVALID
                items_to_update.append(item)
        cls.objects.bulk_update(items_to_update, ["proc_status"], batch_size=100)

    @classmethod
    @profile_classmethod
    def find_duplicated_pkg_names(cls, issns):
        # Busca em ambos os campos de ISSN
        duplicates = (
            cls.objects.filter(Q(issn_print__in=issns) | Q(issn_electronic__in=issns))
            .exclude(pkg_name__isnull=True)
            .exclude(pkg_name="")
            .exclude(
                proc_status__in=[
                    choices.PPXML_STATUS_DUPLICATED,
                    choices.PPXML_STATUS_INVALID,
                ]
            )
            .values("pkg_name")
            .annotate(count=Count("id"))
            .filter(count__gt=1)
        )
        return list(set(item["pkg_name"] for item in duplicates))

    @classmethod
    @profile_classmethod
    def mark_items_as_duplicated(cls, issns):
        ppx_duplicated_pkg_names = PidProviderXML.find_duplicated_pkg_names(issns)
        if not ppx_duplicated_pkg_names:
            return
        cls.objects.filter(pkg_name__in=ppx_duplicated_pkg_names).exclude(
            proc_status=choices.PPXML_STATUS_DUPLICATED
        ).update(
            proc_status=choices.PPXML_STATUS_DUPLICATED,
        )
        return ppx_duplicated_pkg_names

    @classmethod
    @profile_classmethod
    def deduplicate_items(cls, user, issns):
        """
        Corrige todos os artigos marcados como DATA_STATUS_DUPLICATED com base nos ISSNs fornecidos.

        Args:
            issns: Lista de ISSNs para verificar duplicatas.
            user: Usuário que está executando a operação.
        """
        duplicated_pkg_names = cls.find_duplicated_pkg_names(issns)
        for pkg_name in duplicated_pkg_names:
            cls.fix_duplicated_pkg_name(pkg_name, user)
        return duplicated_pkg_names

    @classmethod
    @profile_classmethod
    def fix_duplicated_pkg_name(cls, pkg_name, user):
        """
        Corrige items marcados como PPXML_STATUS_DUPLICATED com base no pkg_name fornecido.

        Args:
            pkg_name: Nome do pacote para verificar duplicatas.
            user: Usuário que está executando a operação.

        Returns:
            int: Número de items atualizados.
        """
        try:
            # select_related("current_version") já vem do manager.
            # prefetch_related com Prefetch + to_attr é necessário aqui
            # porque o loop chama item.other_pid.filter(pid_type="pid_v3"),
            # e um .filter() sobre manager relacionado ignora o cache do
            # prefetch_related simples (só .all() usa o cache) — por isso
            # a filtragem precisa estar dentro do próprio Prefetch.
            items = cls.objects.prefetch_related(
                Prefetch(
                    "other_pid",
                    queryset=OtherPid.objects.filter(pid_type="pid_v3"),
                    to_attr="pid_v3_others",
                )
            ).filter(pkg_name=pkg_name)
            if items.count() <= 1:
                return 0

            most_recent_item = items.order_by("-updated").first()
            if not most_recent_item:
                return 0

            logging.info(
                f"Fixing duplicated PidProviderXML pkg_name={pkg_name} with {items.count()} items. Keeping {most_recent_item.v3} as the correct one."
            )
            # Mantém o artigo mais recente como o correto
            most_recent_item.proc_status = choices.PPXML_STATUS_DEDUPLICATED
            most_recent_item.save()

            for item in items.exclude(id=most_recent_item.id):
                for other_pid in item.pid_v3_others:
                    OtherPid.get_or_create(
                        user=user,
                        pid_type=other_pid.pid_type,
                        pid_in_xml=other_pid.pid_in_xml,
                        # Nota: OtherPid não tem campo current_version, e
                        # sim `version` — corrigido aqui (era
                        # other_pid.current_version, que não existe no
                        # modelo e lançaria AttributeError).
                        version=other_pid.version,
                        pid_provider_xml=most_recent_item,
                    )
                OtherPid.get_or_create(
                    user=user,
                    pid_type="pid_v3",
                    pid_in_xml=item.v3,
                    version=item.get_current_version(),
                    pid_provider_xml=most_recent_item,
                )
        except Exception as exception:
            exc_type, exc_value, exc_traceback = sys.exc_info()
            UnexpectedEvent.create(
                exception=exception,
                exc_traceback=exc_traceback,
                action="pid_provider.models.PidProviderXML.fix_duplicated_pkg_name",
                detail=pkg_name,
            )

    def fix_pkg_name(self, pkg_name):
        if not pkg_name:
            pkg_name = self.xml_with_pre.sps_pkg_name
        if pkg_name and self.pkg_name != pkg_name:
            self.pkg_name = pkg_name
            self.save()
            return True
        return False


class FixPidV2(CommonControlField):
    """
    Uso exclusivo da aplicação Upload
    Para gerenciar os pids v2 que foram ou não corrigidos no Upload e no Core
    """

    pid_provider_xml = models.ForeignKey(
        PidProviderXML, on_delete=models.SET_NULL, null=True, blank=True, unique=True
    )
    incorrect_pid_v2 = models.CharField(
        _("Incorrect v2"), max_length=24, null=True, blank=True
    )
    correct_pid_v2 = models.CharField(
        _("Correct v2"), max_length=24, null=True, blank=True
    )
    fixed_in_upload = models.BooleanField(null=True, blank=True, default=None)
    fixed_in_core = models.BooleanField(null=True, blank=True, default=None)

    base_form_class = CoreAdminModelForm

    panels = [
        FieldPanel("incorrect_pid_v2", read_only=True),
        FieldPanel("correct_pid_v2", read_only=True),
        FieldPanel("fixed_in_core"),
        FieldPanel("fixed_in_upload"),
    ]

    class Meta:
        ordering = ["-updated", "-created"]

        indexes = [
            models.Index(fields=["incorrect_pid_v2"]),
            models.Index(fields=["correct_pid_v2"]),
            models.Index(fields=["fixed_in_core"]),
            models.Index(fields=["fixed_in_upload"]),
        ]

    def __str__(self):
        if self.pid_provider_xml and self.pid_provider_xml.v3:
            return f"{self.pid_provider_xml.v3}"

        return self.correct_pid_v2 or self.incorrect_pid_v2 or "-"

    @staticmethod
    @profile_staticmethod
    def autocomplete_custom_queryset_filter(search_term, request=None):
        return FixPidV2.objects.filter(pid_provider_xml__v3__icontains=search_term)

    @profile_method
    def autocomplete_label(self):
        return str(self)

    @classmethod
    @profile_classmethod
    def get(cls, pid_provider_xml=None):
        if pid_provider_xml:
            return cls.objects.get(pid_provider_xml=pid_provider_xml)
        raise ValueError("FixPidV2.get requires pid_v3")

    @classmethod
    @profile_classmethod
    def create(
        cls,
        user,
        pid_provider_xml=None,
        incorrect_pid_v2=None,
        correct_pid_v2=None,
        fixed_in_core=None,
        fixed_in_upload=None,
    ):
        if (
            correct_pid_v2 == incorrect_pid_v2
            or not correct_pid_v2
            or not incorrect_pid_v2
        ):
            raise ValueError(
                f"FixPidV2.create: Unable to register correct_pid_v2={correct_pid_v2} and incorrect_pid_v2={incorrect_pid_v2} to be fixed"
            )
        try:
            obj = cls()
            obj.pid_provider_xml = pid_provider_xml
            obj.incorrect_pid_v2 = incorrect_pid_v2
            obj.correct_pid_v2 = correct_pid_v2
            obj.fixed_in_core = fixed_in_core
            obj.fixed_in_upload = fixed_in_upload
            obj.creator = user
            obj.save()
            return obj
        except IntegrityError:
            return cls.get(pid_provider_xml)

    @classmethod
    @profile_classmethod
    def create_or_update(
        cls,
        user,
        pid_provider_xml=None,
        incorrect_pid_v2=None,
        correct_pid_v2=None,
        fixed_in_core=None,
        fixed_in_upload=None,
    ):
        try:
            obj = cls.get(
                pid_provider_xml=pid_provider_xml,
            )
            obj.updated_by = user
            obj.fixed_in_core = fixed_in_core or obj.fixed_in_core
            obj.fixed_in_upload = fixed_in_upload or obj.fixed_in_upload
            obj.save()
            return obj
        except cls.DoesNotExist:
            return cls.create(
                user,
                pid_provider_xml,
                incorrect_pid_v2,
                correct_pid_v2,
                fixed_in_core,
                fixed_in_upload,
            )

    @classmethod
    @profile_classmethod
    def get_or_create(
        cls,
        user,
        pid_provider_xml,
        correct_pid_v2,
    ):
        try:
            return cls.objects.get(
                pid_provider_xml=pid_provider_xml,
            )
        except cls.DoesNotExist:
            return cls.create(
                user,
                pid_provider_xml,
                pid_provider_xml.v2,
                correct_pid_v2,
                fixed_in_core=None,
                fixed_in_upload=None,
            )


@register_setting
class PidProviderSetting(BaseGenericSetting):
    record_all_registration_events = models.BooleanField(
        default=False,
        verbose_name=_("Gravar todos os eventos de auditoria"),
        help_text=_(
            "Quando ativo, grava auditoria em PidProviderXMLRegistration mesmo para fluxos limpos (created, updated, skipped)."
        ),
    )

    panels = [
        FieldPanel("record_all_registration_events"),
    ]

    class Meta:
        verbose_name = _("Configurações do PID Provider")


# -----------------------------------------------------------------------------
# [models.py] MODELO NOVO — PidProviderXMLRegistration
# Auditoria por documento. Por padrão, grava apenas em exceções, erros, conflitos
# ou ambiguidades (matched_items). Caso a opção no Wagtail Admin esteja ativa,
# grava em todos os eventos.
# FK nullable (unmatched/error podem não ter PPX).
# -----------------------------------------------------------------------------
class PidProviderXMLRegistration(CommonControlField):
    # registro técnico: o índice de referências do Wagtail (telas de uso do
    # admin) não se aplica e custa várias consultas a cada gravação
    wagtail_reference_index_ignore = True

    LIGHTWEIGHT_STATUSES = {"created", "updated", "skipped"}

    EVENT_CREATED = "created"
    EVENT_UPDATED = "updated"
    EVENT_SKIPPED = "skipped"
    EVENT_FORBIDDEN = "forbidden"
    EVENT_CONFLICT = "conflict"
    EVENT_UNMATCHED = "unmatched"
    EVENT_MULTIPLE_MATCHED = "multiple"
    EVENT_ERROR = "error"
    EVENT_BAD_REQUEST = "bad_request"

    EVENT_STATUS_CHOICES = (
        (EVENT_CREATED, "created"),
        (EVENT_UPDATED, "updated"),
        (EVENT_SKIPPED, "skipped"),
        (EVENT_FORBIDDEN, "forbidden"),
        (EVENT_CONFLICT, "conflict"),
        (EVENT_MULTIPLE_MATCHED, "multiple"),
        (EVENT_UNMATCHED, "unmatched"),
        (EVENT_BAD_REQUEST, "bad_request"),
        (EVENT_ERROR, "error"),
    )

    pid_provider_xml = models.ForeignKey(
        PidProviderXML,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="registration_events",
    )
    pkg_name = models.CharField(
        _("Package name"), max_length=100, null=True, blank=True
    )
    event_status = models.CharField(
        _("Event status"),
        max_length=15,
        null=True,
        blank=True,
        choices=EVENT_STATUS_CHOICES,
    )
    detail = models.JSONField(_("Detail"), null=True, blank=True)

    base_form_class = CoreAdminModelForm

    panels = [
        FieldPanel("event_status", read_only=True),
        FieldPanel("pkg_name", read_only=True),
        AutocompletePanel("pid_provider_xml", read_only=True),
        FieldPanel("detail", widget=ReadOnlyPrettyJSONWidget(), read_only=True),
    ]

    class Meta:
        ordering = ["-created"]
        verbose_name = _("PidProviderXML Registration")
        verbose_name_plural = _("PidProviderXML Registrations")
        indexes = [
            models.Index(fields=["pkg_name"]),
            models.Index(fields=["event_status"]),
            models.Index(fields=["-created"]),
            models.Index(fields=["pid_provider_xml"]),
        ]

    def __str__(self):
        return f"{self.pkg_name} {self.event_status} {self.created}"

    @staticmethod
    def _serialize_detail(detail):
        """
        O detail do detail contém o objeto PidProviderXML em
        detail['registered']. Para gravar em JSON, troca pelo v3/id.
        """
        if not detail:
            return None
        data = dict(detail)
        registered = data.get("registered")
        if registered is not None and hasattr(registered, "v3"):
            data["registered"] = {"id": registered.id, "v3": registered.v3}
        return data

    @classmethod
    def record(
        cls, user, event_status, pid_provider_xml=None, pkg_name=None, detail=None
    ):
        try:
            obj = cls()
            obj.creator = user
            obj.pid_provider_xml = pid_provider_xml
            obj.pkg_name = pkg_name or (pid_provider_xml and pid_provider_xml.pkg_name)
            obj.event_status = event_status
            if event_status not in cls.LIGHTWEIGHT_STATUSES:
                obj.detail = cls._serialize_detail(detail)
            obj.save()
            return obj
        except Exception as e:
            logging.exception(f"Unable to record PidProviderXMLRegistration: {e}")
            return None


class PidV3Elimination(CommonControlField):
    """
    Auditoria das eliminações de PID v3 pedidas pelo Upload.

    ``creator`` é o usuário da API que enviou o comando, e ``created``, a data
    da eliminação. ``detail`` identifica o que foi eliminado. Não tem vínculo
    com os registros, porque eles deixam de existir.
    """

    wagtail_reference_index_ignore = True

    pid_v3 = models.CharField(_("PID v3"), max_length=23)
    total_records = models.PositiveIntegerField(_("PID records"), default=0)
    total_articles = models.PositiveIntegerField(_("Articles"), default=0)
    detail = models.JSONField(_("Detail"), null=True, blank=True)

    class Meta:
        ordering = ["-created"]
        verbose_name = _("PID v3 elimination")
        verbose_name_plural = _("PID v3 eliminations")
        indexes = [
            models.Index(fields=["pid_v3"]),
            models.Index(fields=["-created"]),
        ]

    def __str__(self):
        return f"{self.pid_v3} {self.created}"
