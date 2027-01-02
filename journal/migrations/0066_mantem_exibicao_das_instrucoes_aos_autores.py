from django.db import migrations
from django.db.models import Q

TOPIC_MODELS = (
    "AcceptedDocumentTypes",
    "AuthorsContributions",
    "DigitalAssets",
    "CitationsAndReferences",
    "SuppDocsRequiredForSubmission",
    "FinancingStatement",
    "Acknowledgements",
    "AdditionalInformation",
)


def keep_current_display(apps, schema_editor):
    """
    Até aqui o site mostrava os tópicos quando havia algum com idioma.
    Mantém o que cada periódico já mostra.
    """
    with_topics = Q()
    for name in TOPIC_MODELS:
        with_topics |= Q(
            journal__in=apps.get_model("journal", name)
            .objects.filter(journal__isnull=False, language__isnull=False)
            .values("journal")
        )
    apps.get_model("journal", "SciELOJournal").objects.filter(with_topics).update(
        show_structured_author_instructions=True
    )


class Migration(migrations.Migration):

    dependencies = [
        ("journal", "0065_separa_formularios_de_journal"),
    ]

    operations = [
        migrations.RunPython(keep_current_display, migrations.RunPython.noop),
    ]
