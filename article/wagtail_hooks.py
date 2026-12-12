from django.urls import path, reverse
from django.utils.functional import cached_property
from django.utils.translation import gettext_lazy as _
from wagtail import hooks
from wagtail.admin.viewsets.base import ViewSet
from wagtail.snippets.models import register_snippet
from wagtail.snippets.views.snippets import SnippetViewSet, SnippetViewSetGroup

from article.models import (
    Article,
    ArticleExporter,
    ArticleFormat,
    ArticleFunding,
    ArticleSource,
    ArticleAvailability,
    AMArticle,
    ArticlePeerReviewStats
)
from article.views import article_source_dates_view
from config.menu import get_menu_order


class ArticleAvailabilitySnippetViewSet(SnippetViewSet):
    model = ArticleAvailability
    menu_label = _("Article Availability")
    menu_icon = "link"
    menu_order = 1

    list_display = ["url", "collection", "available", "error", "updated"]
    list_filter = ["collection", "lang", "fmt", "available", "error"]
    search_fields = [
        "url",
        "article__sps_pkg_name",
        "article__pid_v3",
        "article__pid_v2",
    ]
    icon = "link"
    menu_label = _("Article Availability")


# register_snippet(ArticleAvailabilitySnippetViewSet)


class ArticleSnippetViewSet(SnippetViewSet):
    model = Article
    menu_label = _("Article")
    menu_icon = "folder"
    menu_order = 1

    list_display = (
        "sps_pkg_name",
        "pid_v3",
        "pid_v2",
        "is_classic_public",
        "is_new_public",
        "valid",
        "data_status",
        "created",
        "updated",
    )
    list_filter = [
        "is_public",
        "is_classic_public",
        "is_new_public",
        "data_status",
        "valid",
        "journal__scielojournal__collection",
        "article_type",
        "data_availability_status",
    ]
    search_fields = (
        "titles__plain_text",
        "pid_v2",
        "doi__value",
        "sps_pkg_name",
        "pid_v3",
    )


class ArticleExporterSnippetViewSet(SnippetViewSet):
    model = ArticleExporter
    menu_label = _("Article Export")
    menu_icon = "folder"
    menu_order = 100

    list_display = ("parent", "collection", "destination", "status", "updated")
    list_filter = (
        "collection",
        "destination",
        "status",
    )
    search_fields = ("parent__pid_v3", "parent__sps_pkg_name")


class ArticleFormatSnippetViewSet(SnippetViewSet):
    model = ArticleFormat
    menu_label = _("Article Format")
    menu_icon = "folder"
    menu_order = 500

    list_display = (
        "article",
        "format_name",
        "version",
        "valid",
        "created",
        "updated",
    )
    list_filter = ("format_name", "version", "valid")
    search_fields = (
        "article__sps_pkg_name",
        "format_name",
        "version",
    )


# register_snippet(ArticleFormatSnippetViewSet)


class ArticleFundingSnippetViewSet(SnippetViewSet):
    model = ArticleFunding
    menu_label = _("Article Funding")
    menu_icon = "folder"
    menu_order = 200

    list_display = ("award_id", "funding_source")
    search_fields = (
        "award_id",
        "funding_source__name",
        "funding_source__institution_type",
    )


class ArticleSourceSnippetViewSet(SnippetViewSet):
    """Custom ViewSet for ArticleSource snippets"""

    model = ArticleSource
    menu_label = _("Article Sources")
    menu_icon = "doc-full"
    menu_order = 200

    list_display = [
        "pid",
        "collection",
        "status",
        "source_date",
        "updated",
    ]
    list_filter = [
        "status",
        "collection",

    ]
    search_fields = ["pid_provider_xml__v3", "pid"]
    ordering = ["-source_date"]
    list_per_page = 25


# register_snippet(ArticleSourceSnippetViewSet)

class AMArticleSnippetViewSet(SnippetViewSet):
    """ViewSet for AMArticle (Legacy Article) snippets"""
    
    model = AMArticle
    menu_label = _("Legacy Articles")
    menu_icon = "doc-full-inverse"
    menu_order = 300
    
    list_display = [
        "pid",
        "collection",
        "new_record",
        "status",
        "allow_import_from_am",
        "allow_export_to_am",
        "processing_date",
        "updated",
    ]
    list_filter = [
        "status",
        "allow_import_from_am",
        "allow_export_to_am",
        "collection",
        "processing_date",
    ]
    search_fields = [
        "pid",
        "collection__acron3",
        "new_record__pid_v3",
        "new_record__sps_pkg_name",
    ]
    ordering = ["-updated"]
    list_per_page = 25


class ArticlePeerReviewStatsSnippetViewSet(SnippetViewSet):
    model = ArticlePeerReviewStats
    menu_label = _("Peer Review Stats")
    menu_icon = "chart-bar"
    menu_order = 400

    list_display = (
        "sps_pkg_name",
        "pid_v3",
        "pid_v2",
        "days_preprint_to_received",
        "days_received_to_accepted",
        "days_accepted_to_published",
        "days_preprint_to_published",
        "days_receive_to_published",
    )
    list_filter = [
        "journal__scielojournal__collection",
        "issue__year",
        "journal",
        "article_type",
        # Filtros de range livre para o usuário informar valores
        "days_preprint_to_received",
        "days_received_to_accepted",
        "days_accepted_to_published",
        
        # Filtros para flags de estimativa
        "days_receive_to_published_estimated",
    ]
    search_fields = (
        "titles__plain_text",
        "pid_v2",
        "sps_pkg_name",
        "pid_v3",
    )
    ordering = ["-updated"]
    list_per_page = 25


class VisualElementTotalsViewSet(ViewSet):
    name = "visual_element_totals"
    icon = "table"
    menu_label = _("Figure, Table and Equation Counts")
    add_to_admin_menu = False

    @cached_property
    def menu_url(self):
        return reverse("visual_element_totals")


class ArticleSourceDatesViewSet(ViewSet):
    name = "article_source_dates"
    icon = "table"
    menu_label = _("Article Source Dates by Month")
    add_to_admin_menu = False

    @cached_property
    def menu_url(self):
        return reverse("article_source_dates")


class ArticleSnippetViewSetGroup(SnippetViewSetGroup):
    menu_label = _("Articles")
    menu_icon = "folder-open-inverse"
    menu_order = get_menu_order("article")
    items = (
        ArticleSnippetViewSet,
        ArticleAvailabilitySnippetViewSet,
        ArticleExporterSnippetViewSet,
        ArticleFormatSnippetViewSet,
        ArticleFundingSnippetViewSet,
        ArticleSourceSnippetViewSet,
        AMArticleSnippetViewSet,
        ArticlePeerReviewStatsSnippetViewSet,
        VisualElementTotalsViewSet,
        ArticleSourceDatesViewSet,
    )


register_snippet(ArticleSnippetViewSetGroup)


@hooks.register("register_admin_urls")
def register_article_source_dates_urls():
    return [
        path(
            "article/source-dates/",
            article_source_dates_view,
            name="article_source_dates",
        ),
    ]
