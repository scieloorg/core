from django.db import migrations
from django.db.models import Count


def remove_duplicated_amissue(apps, schema_editor):
    """
    Mantém um único AMIssue por (collection, pid).

    Prioridade do registro mantido: com data > com url > atualizado mais
    recentemente. Se o mantido não tem new_record, herda o de um duplicado.
    """
    AMIssue = apps.get_model("issue", "AMIssue")
    groups = (
        AMIssue.objects.values("collection_id", "pid")
        .annotate(n=Count("id"))
        .filter(n__gt=1)
    )
    for group in groups:
        items = list(
            AMIssue.objects.filter(
                collection_id=group["collection_id"], pid=group["pid"]
            )
        )
        items.sort(
            key=lambda x: (
                x.data is not None,
                x.url is not None,
                x.updated or x.created,
            ),
            reverse=True,
        )
        keep, others = items[0], items[1:]
        if keep.new_record_id is None:
            for item in others:
                if item.new_record_id:
                    keep.new_record_id = item.new_record_id
                    keep.save(update_fields=["new_record"])
                    break
        AMIssue.objects.filter(id__in=[x.id for x in others]).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("issue", "0021_tableofcontents_journal_toc_and_more"),
    ]

    operations = [
        migrations.RunPython(remove_duplicated_amissue, migrations.RunPython.noop),
        migrations.AlterUniqueTogether(
            name="amissue",
            unique_together={("collection", "pid")},
        ),
    ]
