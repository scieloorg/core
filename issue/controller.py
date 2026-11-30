import json
import logging
import sys
import traceback

from core.mongodb import write_item
from issue.models import Issue, IssueExporter
from tracker.models import UnexpectedEvent


def export_issue_to_articlemeta(
    user,
    issue,
    collection_acron_list=None,
    force_update=None,
    version=None,
):
    try:
        events = None
        if not issue:
            raise ValueError("export_issue_to_articlemeta requires issue")
        legacy_keys_items = list(issue.get_legacy_keys(collection_acron_list, is_active=True))
        if not legacy_keys_items:
            UnexpectedEvent.create(
                exception=ValueError("No legacy keys found for issue"),
                detail={
                    "operation": "export_issue_to_articlemeta",
                    "issue": str(issue),
                    "collection_acron_list": collection_acron_list,
                    "force_update": force_update,
                    "events": events,
                },
            )
            return
        for legacy_keys in legacy_keys_items:
            try:
                exporter = None
                response = None
                events = []
                col = legacy_keys.get("collection")
                pid = legacy_keys.get("pid")
                logging.info(
                    (user, issue, "articlemeta", pid, col, version, force_update)
                )
                events.append("check articlemeta exportation demand")
                exporter = IssueExporter.get_demand(
                    user, issue, "articlemeta", pid, col, version, force_update
                )
                if not exporter:
                    # não encontrou necessidade de exportar
                    continue

                events.append("building articlemeta format for issue")
                issue_data = issue.articlemeta_format(col.acron3)

                try:
                    json.dumps(issue_data)
                except Exception as e:
                    logging.exception(e)
                    response = str(issue_data)
                    raise e

                events.append("writing issue to articlemeta database")
                response = write_item("issues", issue_data)
                exporter.finish(
                    user,
                    completed=True,
                    events=events,
                    response=response,
                    errors=None,
                    exceptions=None,
                )
            except Exception as e:
                exc_type, exc_value, exc_traceback = sys.exc_info()
                if exporter:
                    exporter.finish(
                        user,
                        completed=False,
                        events=events,
                        response=response,
                        errors=None,
                        exceptions=traceback.format_exc(),
                    )
                else:
                    UnexpectedEvent.create(
                        exception=e,
                        exc_traceback=exc_traceback,
                        detail={
                            "operation": "export_article_to_articlemeta",
                            "issue": str(issue),
                            "collection": str(col),
                            "events": events,
                            "traceback": traceback.format_exc(),
                        },
                    )

    except Exception as e:
        exc_type, exc_value, exc_traceback = sys.exc_info()
        UnexpectedEvent.create(
            exception=e,
            exc_traceback=exc_traceback,
            detail={
                "operation": "export_issue_to_articlemeta",
                "issue": issue,
                "collection_acron_list": collection_acron_list,
                "force_update": force_update,
                "events": events,
            },
        )


def bulk_export_issues_to_articlemeta(
    user=None,
    collection_acron_list=None,
    journal_acron_list=None,
    publication_year=None,
    volume=None,
    number=None,
    supplement=None,
    from_date=None,
    until_date=None,
    days_to_go_back=None,
    force_update=None,
    version=None,
):
    """
    Export issues to ArticleMeta Database with flexible filtering.

    Args:
        user: User object for authentication
        collection_acron_list: List of collections acronyms (e.g., ["scl", "mex"])
        journal_acron_list: List of journal acronyms to filter
        publication_year: Filter by publication year
        volume: Filter by volume number
        number: Filter by issue number
        supplement: Filter by supplement
        from_date: Export issues modified from this date
        until_date: Export issues modified until this date
        days_to_go_back: Export issues modified from this number of days ago
        force_update: Force update existing records
        version: Version identifier for export
    """
    try:
        queryset = Issue.select_issues(
            collection_acron_list=collection_acron_list,
            journal_acron_list=journal_acron_list,
            publication_year=publication_year,
            volume=volume,
            number=number,
            supplement=supplement,
            from_date=from_date,
            until_date=until_date,
            days_to_go_back=days_to_go_back,
        )
        if not queryset.exists():
            UnexpectedEvent.create(
                exception=ValueError("No issues found for the given filters"),
                detail={
                    "function": "bulk_export_issues_to_articlemeta",
                    "collection_acron_list": collection_acron_list,
                    "journal_acron_list": journal_acron_list,
                    "publication_year": publication_year,
                    "volume": volume,
                    "number": number,
                    "supplement": supplement,
                    "from_date": str(from_date) if from_date else None,
                    "until_date": str(until_date) if until_date else None,
                    "days_to_go_back": days_to_go_back,
                    "force_update": force_update,
                },
            )
            return
        for issue in queryset.iterator():
            try:
                export_issue_to_articlemeta(
                    user,
                    issue=issue,
                    collection_acron_list=collection_acron_list,
                    force_update=force_update,
                    version=version,
                )
            except Exception as e:
                # Registra erro do issue mas continua processando outros
                exc_type, exc_value, exc_traceback = sys.exc_info()
                UnexpectedEvent.create(
                    exception=e,
                    exc_traceback=exc_traceback,
                    detail={
                        "function": "bulk_export_issues_to_articlemeta",
                        "issue_id": issue.id,
                        "journal_acron": getattr(issue, "journal_acron", None),
                        "publication_year": getattr(issue, "publication_year", None),
                        "volume": getattr(issue, "volume", None),
                        "number": getattr(issue, "number", None),
                        "supplement": getattr(issue, "supplement", None),
                        "force_update": force_update,
                    },
                )
                continue
                
    except Exception as e:
        exc_type, exc_value, exc_traceback = sys.exc_info()
        UnexpectedEvent.create(
            exception=e,
            exc_traceback=exc_traceback,
            detail={
                "function": "bulk_export_issues_to_articlemeta",
                "collection_acron_list": collection_acron_list,
                "journal_acron_list": journal_acron_list,
                "publication_year": publication_year,
                "volume": volume,
                "number": number,
                "supplement": supplement,
                "from_date": str(from_date) if from_date else None,
                "until_date": str(until_date) if until_date else None,
                "days_to_go_back": days_to_go_back,
                "force_update": force_update,
            },
        )
        raise

def create_missing_am_issues(user, collection_acron_list=None, journal_acron_list=None):
    """
    Cria AMIssue (PID legado) para fascículos de coleções novas
    (platform_status="new"), que não têm PID do site clássico.

    Fascículos criados antes de o cadastro gerar o AMIssue ficaram sem
    PID; aqui é gerado o PID somente das coleções que ainda não o têm.
    PID existente nunca é recalculado.
    """
    from collection.models import Collection

    collections = Collection.objects.filter(platform_status="new")
    if collection_acron_list:
        if not isinstance(collection_acron_list, (list, tuple)):
            collection_acron_list = [collection_acron_list]
        collections = collections.filter(acron3__in=collection_acron_list)

    if journal_acron_list and not isinstance(journal_acron_list, (list, tuple)):
        journal_acron_list = [journal_acron_list]

    result = {}
    for collection in collections:
        stats = {"created": 0, "skipped": 0, "errors": 0}
        result[collection.acron3] = stats

        params = {"journal__scielojournal__collection": collection}
        if journal_acron_list:
            params["journal__scielojournal__journal_acron__in"] = journal_acron_list
        issues = (
            Issue.objects.filter(**params)
            .exclude(legacy_issue__collection=collection)
            .select_related("journal")
            .distinct()
            # ordem estável: em colisão de sufixo, o mais antigo fica com o menor PID
            .order_by("journal_id", "year", "created", "id")
        )
        for issue in issues.iterator():
            try:
                issue.create_legacy_keys(
                    user, force_update=True, collections=[collection]
                )
                if issue.legacy_issue.filter(collection=collection).exists():
                    stats["created"] += 1
                else:
                    # sem issn_scielo ou sem ano
                    stats["skipped"] += 1
            except Exception as e:
                stats["errors"] += 1
                exc_type, exc_value, exc_traceback = sys.exc_info()
                UnexpectedEvent.create(
                    exception=e,
                    exc_traceback=exc_traceback,
                    detail={
                        "operation": "create_missing_am_issues",
                        "collection": collection.acron3,
                        "issue": str(issue),
                    },
                )
    return result
