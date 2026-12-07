"""
Escopo dos dados de depósito de DOI por usuário.

O usuário que realiza ou configura o depósito pode ser de qualquer grupo:

- superusuário: todos os registros
- Collection Team: registros dos periódicos das suas coleções
- Journal Team: registros dos seus periódicos

Em todos os casos, o usuário também vê os registros que criou (por exemplo,
um responsável pelo depósito ainda sem prefixo) e os vinculados às contas
Crossref (CrossrefAccount) às quais está vinculado.

A permissão de realizar e alterar depósitos depende, além disso, da conta
Crossref (ver CrossrefAccount.user_can_deposit).
"""
from django.db.models import Q

from journal.models import Journal


def get_user_journals(user):
    """
    Periódicos que o usuário pode gerir ou None, se pode gerir todos
    """
    if not user or not user.is_authenticated:
        return Journal.objects.none()
    if user.is_superuser:
        return None
    if user.has_collection_permission and user.collection_ids:
        return Journal.objects.filter(
            scielojournal__collection__in=user.collection_ids
        ).distinct()
    if user.has_journal_permission and user.journal_ids:
        return Journal.objects.filter(id__in=user.journal_ids)
    return Journal.objects.none()


def filter_by_user(queryset, user, journal_lookup, user_lookup=None):
    """
    Restringe queryset aos registros dos periódicos do usuário (journal_lookup
    é o caminho até o periódico), criados por ele ou vinculados a ele
    (user_lookup é o caminho até o usuário, por exemplo, pela conta Crossref)
    """
    if not user or not user.is_authenticated:
        return queryset.none()
    journals = get_user_journals(user)
    if journals is None:
        return queryset
    q = Q(**{f"{journal_lookup}__in": journals}) | Q(creator=user)
    if user_lookup:
        q |= Q(**{user_lookup: user})
    return queryset.filter(q).distinct()
