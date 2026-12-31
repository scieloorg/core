from django.conf import settings
from rest_framework.routers import DefaultRouter, SimpleRouter

from article.api.v1.views import ArticleViewSet, CreditViewSet
from collection.api.v1.view import CollectionViewSet
from issue.api.v1.views import IssueViewSet
from journal.api.v1.views import CrossmarkPolicyViewSet, JournalViewSet
from pid_provider.api.v1.views import (
    EliminatePidV3ViewSet,
    FixPidV2ViewSet,
    PidProviderViewSet,
)
from xml_validation.api.v1.views import ValidationConfigSerializerView

app_name = "pid_provider"

if settings.DEBUG:
    router = DefaultRouter()
else:
    router = SimpleRouter()

router.register("article", ArticleViewSet, basename="Article")
router.register("credit", CreditViewSet, basename="credit")
router.register("issue", IssueViewSet, basename="Issue")
router.register("pid_provider", PidProviderViewSet, basename="pid_provider")
router.register("fix_pid_v2", FixPidV2ViewSet, basename="fix_pid_v2")
router.register("eliminate_pid_v3", EliminatePidV3ViewSet, basename="eliminate_pid_v3")
router.register("journal", JournalViewSet, basename="journal")
router.register(
    "xml_validation", ValidationConfigSerializerView, basename="xml_validation"
)
router.register("collection", CollectionViewSet, basename="collection")
router.register("crossmarkpolicy", CrossmarkPolicyViewSet, basename="crossmarkpolicy")

urlpatterns = router.urls
