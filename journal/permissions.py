from core.permissions import UserScopedPermissionPolicy
from journal.models import SciELOJournal


def filter_by_user_journals(queryset, user, journal_lookup="pk"):
    """
    Restringe queryset aos periódicos do usuário: os das suas coleções
    (COLLECTION_TEAM) ou os seus (JOURNAL_TEAM). journal_lookup é o caminho
    do modelo de queryset até o periódico.
    """
    if not user.is_authenticated:
        return queryset.none()
    if user.is_superuser:
        return queryset
    if user.has_collection_permission:
        journals = SciELOJournal.objects.filter(
            collection__in=user.collection.all(), journal__isnull=False
        ).values("journal")
    elif user.has_journal_permission:
        journals = user.journal.values("pk")
    else:
        return queryset.none()
    return queryset.filter(**{f"{journal_lookup}__in": journals})


def filter_scielo_journals_by_user(queryset, user):
    """Como filter_by_user_journals, mas só os registros da própria coleção."""
    if user.is_superuser:
        return queryset
    if user.journal_ids:
        return queryset.filter(journal__in=user.journal_ids)
    if user.collection_ids:
        return queryset.filter(collection__in=user.collection_ids)
    return queryset.none()


def filter_superuser_only(queryset, user):
    return queryset if user.is_superuser else queryset.none()


class JournalPermissionPolicy(UserScopedPermissionPolicy):
    """Permissões do modelo, restritas aos periódicos do usuário."""

    def __init__(self, model, journal_lookup="pk"):
        super().__init__(model)
        self.journal_lookup = journal_lookup

    def filter_queryset(self, queryset, user):
        return filter_by_user_journals(queryset, user, self.journal_lookup)


class SciELOJournalPermissionPolicy(UserScopedPermissionPolicy):
    def filter_queryset(self, queryset, user):
        return filter_scielo_journals_by_user(queryset, user)


class SuperuserPermissionPolicy(UserScopedPermissionPolicy):
    def filter_queryset(self, queryset, user):
        return filter_superuser_only(queryset, user)

    def user_has_permission(self, user, action):
        return user.is_active and user.is_superuser
