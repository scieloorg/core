from django.core.exceptions import PermissionDenied
from django.utils.translation import gettext_lazy as _
from wagtail import hooks
from wagtail.snippets.models import register_snippet
from wagtail.snippets.views.snippets import SnippetViewSetGroup

from collection.filters import CollectionFilterViewSetMixin
from config.menu import get_menu_order
from core.viewsets import CommonControlFieldViewSet, ReadOnlyPermissionPolicy
from pid_provider.models import (
    FixPidV2,
    OtherPid,
    PidProviderConfig,
    PidProviderXML,
    PidProviderXMLRegistration,
    PidV3Elimination,
    XMLVersion,
)


class PidProviderXMLViewSet(CollectionFilterViewSetMixin, CommonControlFieldViewSet):
    model = PidProviderXML
    menu_label = _("Pid Provider XMLs")
    menu_icon = "folder"
    menu_order = 300
    add_to_settings_menu = False
    list_per_page = 20

    # Configuração de listagem
    list_display = [
        "pkg_name",
        "collection_list",
        "v3",
        "v2",
        "aop_pid",
        "proc_status",
        "other_pid_count",
        "updated",
    ]
    list_filter = {
        "proc_status": ["exact"],
        "collections": ["exact"],
        "pub_year": ["exact", "gte", "lte"],
        "other_pid_count": ["exact", "gte", "lte"],
        "registered_in_core": ["exact"],
    }
    search_fields = (
        "pkg_name",
        "v3",
        "v2",
        "aop_pid",
        "main_doi",
        "pub_year",
        "available_since",
    )

    # Configuração de export
    list_export = [
        "pkg_name",
        "proc_status",
        "v3",
        "v2",
        "aop_pid",
        "main_doi",
        "pub_year",
        "available_since",
        "other_pid_count",
        "registered_in_core",
    ]
    export_filename = "pid_provider_xmls"


class OtherPidViewSet(CommonControlFieldViewSet):
    model = OtherPid
    menu_label = _("Pid Changes")
    menu_icon = "folder"
    menu_order = 300
    add_to_settings_menu = False
    list_per_page = 10

    # Configuração de listagem
    list_display = [
        "pid_provider_xml",
        "pid_in_xml",
        "pid_type",
        "created",
        "updated",
    ]
    list_filter = {
        "pid_type": ["exact"],
    }
    search_fields = ("pid_in_xml", "pid_provider_xml__v3", "pid_provider_xml__pkg_name")

    # Configuração de export
    list_export = [
        "pid_provider_xml",
        "pid_in_xml",
        "pid_type",
        "created",
        "updated",
    ]
    export_filename = "other_pids"


class PidProviderConfigViewSet(CommonControlFieldViewSet):
    model = PidProviderConfig
    menu_label = _("Pid Provider Config")
    menu_icon = "folder"
    menu_order = 300
    add_to_settings_menu = False
    list_per_page = 10

    # Configuração de listagem
    list_display = [
        "pid_provider_api_post_xml",
        "pid_provider_api_get_token",
    ]

    # Configuração de export
    list_export = [
        "pid_provider_api_post_xml",
        "pid_provider_api_get_token",
    ]
    export_filename = "pid_provider_config"


class FixPidV2ViewSet(CommonControlFieldViewSet):
    model = FixPidV2
    menu_label = _("Fix pid v2")
    menu_icon = "folder"
    add_to_settings_menu = False
    list_per_page = 10

    # Configuração de listagem
    list_display = [
        "pid_provider_xml",
        "correct_pid_v2",
        "fixed_in_core",
        "fixed_in_upload",
        "created",
        "updated",
    ]
    list_filter = {
        "fixed_in_core": ["exact"],
        "fixed_in_upload": ["exact"],
    }
    search_fields = (
        "correct_pid_v2",
        "pid_provider_xml__v3",
        "pid_provider_xml__pkg_name",
    )

    # Configuração de export
    list_export = [
        "pid_provider_xml",
        "correct_pid_v2",
        "fixed_in_core",
        "fixed_in_upload",
        "created",
        "updated",
    ]
    export_filename = "fix_pid_v2"


class XMLVersionViewSet(CommonControlFieldViewSet):
    model = XMLVersion
    menu_label = _("XML Versions")
    menu_icon = "folder"
    menu_order = 300
    add_to_settings_menu = False
    list_per_page = 10

    # Configuração de listagem
    list_display = [
        "pid_provider_xml",
        "file",
        "finger_print",
        "updated",
    ]
    search_fields = (
        "file__path",
        "pid_provider_xml__v3",
        "pid_provider_xml__v2",
        "pid_provider_xml__aop_pid",
        "pid_provider_xml__pkg_name",
        "pub_year",
        "available_since",
    )


class PidProviderXMLRegistrationViewSet(CommonControlFieldViewSet):
    model = PidProviderXMLRegistration
    icon = "doc-empty-inverse"
    menu_label = _("PID Registration Events")
    menu_name = "pid_provider_xml_registration"

    # ordenação na listagem
    ordering = ["-created"]

    # colunas da listagem
    list_display = (
        "pkg_name",
        "event_status",
        "pid_provider_xml",
        "created",
    )

    # filtros laterais
    list_filter = ("event_status", "created")

    # busca
    search_fields = ("pkg_name", "pid_provider_xml__v2", "pid_provider_xml__v3")

    # paginação (tabela cresce em volume)
    list_per_page = 50

    def get_queryset(self, request):
        # super = CommonControlFieldViewSet
        queryset = super().get_queryset(request)
        if queryset is None:
            queryset = self.model._default_manager.all()
        return queryset.select_related("pid_provider_xml")


class PidV3EliminationViewSet(CommonControlFieldViewSet):
    """Auditoria: somente consulta."""

    model = PidV3Elimination
    menu_label = _("PID v3 eliminations")
    menu_name = "pid_v3_elimination"
    icon = "bin"
    ordering = ["-created"]
    list_per_page = 50
    inspect_view_enabled = True
    list_display = ["pid_v3", "total_records", "total_articles", "creator", "created"]
    list_filter = {"created": ["gte", "lte"]}
    search_fields = ("pid_v3",)
    inspect_view_fields = [
        "pid_v3",
        "total_records",
        "total_articles",
        "creator",
        "created",
        "detail",
    ]
    list_export = inspect_view_fields
    export_filename = "pid_v3_eliminations"

    @property
    def permission_policy(self):
        return ReadOnlyPermissionPolicy(self.model)


@hooks.register("before_delete_snippet")
def keep_pid_v3_eliminations(request, instances):
    """A exclusão em lote do Wagtail não consulta a permission_policy."""
    if any(isinstance(instance, PidV3Elimination) for instance in instances):
        raise PermissionDenied


# Grupo de ViewSets
class PidProviderViewSetGroup(SnippetViewSetGroup):
    menu_label = _("Pid Provider")
    menu_icon = "folder-open-inverse"
    menu_order = get_menu_order("pid_provider")
    items = (
        PidProviderXMLViewSet,
        OtherPidViewSet,
        FixPidV2ViewSet,
        PidProviderConfigViewSet,
        XMLVersionViewSet,
        PidProviderXMLRegistrationViewSet,
        PidV3EliminationViewSet,
    )


# Registrar o grupo de snippets
register_snippet(PidProviderViewSetGroup)
