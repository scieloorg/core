import logging

from django.db import migrations, models
from django.db.models import Count, F

logger = logging.getLogger(__name__)

UNIQUE_FIELDS = ("journal_acron", "issn_scielo")


def resolve_duplicates(apps, schema_editor):
    """
    Prepara os dados existentes para as UniqueConstraint (collection,
    journal_acron) e (collection, issn_scielo), sem apagar registros:

    - "" passa a NULL (NULL não viola UniqueConstraint)
    - em cada grupo repetido, o valor fica no registro mais antigo com
      periódico; nos demais, o campo passa a NULL e a alteração é registrada
      no log, para correção manual no admin
    """
    SciELOJournal = apps.get_model("journal", "SciELOJournal")
    for field in UNIQUE_FIELDS:
        SciELOJournal.objects.filter(**{field: ""}).update(**{field: None})

        duplicated = (
            SciELOJournal.objects.filter(
                collection__isnull=False, **{f"{field}__isnull": False}
            )
            .values("collection_id", field)
            .annotate(total=Count("id"))
            .filter(total__gt=1)
        )
        for group in duplicated:
            ids = list(
                SciELOJournal.objects.filter(
                    collection_id=group["collection_id"], **{field: group[field]}
                )
                .order_by(F("journal").asc(nulls_last=True), "id")
                .values_list("id", flat=True)
            )
            kept, others = ids[0], ids[1:]
            SciELOJournal.objects.filter(id__in=others).update(**{field: None})
            logger.warning(
                "SciELOJournal %s=%r duplicated in collection %s: kept in id=%s, "
                "set to NULL in ids=%s",
                field,
                group[field],
                group["collection_id"],
                kept,
                others,
            )


class Migration(migrations.Migration):

    dependencies = [
        ("journal", "0061_amjournal_allow_export_to_am_and_more"),
    ]

    operations = [
        migrations.RunPython(resolve_duplicates, migrations.RunPython.noop),
    ]
