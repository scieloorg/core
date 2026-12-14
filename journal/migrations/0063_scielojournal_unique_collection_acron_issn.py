from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("journal", "0062_scielojournal_resolve_duplicated_acron_issn"),
    ]

    operations = [
        migrations.AddConstraint(
            model_name="scielojournal",
            constraint=models.UniqueConstraint(
                fields=("collection", "journal_acron"),
                name="unique_scielojournal_collection_journal_acron",
                violation_error_message="This acronym is already used in this collection.",
            ),
        ),
        migrations.AddConstraint(
            model_name="scielojournal",
            constraint=models.UniqueConstraint(
                fields=("collection", "issn_scielo"),
                name="unique_scielojournal_collection_issn_scielo",
                violation_error_message="This ISSN is already registered in this collection.",
            ),
        ),
    ]
