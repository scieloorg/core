import django.contrib.postgres.indexes
import django.db.models.fields.json
from django.contrib.postgres.operations import AddIndexConcurrently
from django.db import migrations


class Migration(migrations.Migration):
    # CREATE INDEX CONCURRENTLY não roda dentro de transação e não bloqueia
    # escritas em article_article durante a criação
    atomic = False

    dependencies = [
        ("article", "0054_credit"),
    ]

    operations = [
        AddIndexConcurrently(
            model_name="article",
            index=django.contrib.postgres.indexes.GinIndex(
                django.db.models.fields.json.KeyTransform(
                    "failed_attributes", "errors"
                ),
                name="article_failed_attributes_gin",
            ),
        ),
    ]
