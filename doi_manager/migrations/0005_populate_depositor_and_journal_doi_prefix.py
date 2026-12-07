"""
Popula os novos modelos a partir dos dados existentes:

- DOIDepositor: um por combinação de depositor_name, depositor_email_address
  e registrant dos CrossRefConfiguration, que passam a apontar para ele
- JournalDOIPrefix: um por Journal com crossref_configuration, sem datas
  (período desconhecido)
"""
from django.db import migrations


def populate(apps, schema_editor):
    CrossRefConfiguration = apps.get_model("doi_manager", "CrossRefConfiguration")
    DOIDepositor = apps.get_model("doi_manager", "DOIDepositor")
    JournalDOIPrefix = apps.get_model("doi_manager", "JournalDOIPrefix")
    Journal = apps.get_model("journal", "Journal")

    depositors = {}
    for config in CrossRefConfiguration.objects.filter(depositor__isnull=True):
        key = (
            config.depositor_name or "",
            config.depositor_email_address or "",
            config.registrant or "",
        )
        if not any(key):
            continue
        if key not in depositors:
            depositors[key] = DOIDepositor.objects.create(
                name=config.registrant or config.depositor_name or config.depositor_email_address,
                depositor_name=config.depositor_name,
                depositor_email_address=config.depositor_email_address,
                registrant=config.registrant,
                creator_id=config.creator_id,
            )
        config.depositor = depositors[key]
        config.save(update_fields=["depositor"])

    journals = Journal.objects.filter(crossref_configuration__isnull=False)
    for journal in journals.iterator():
        if JournalDOIPrefix.objects.filter(journal=journal).exists():
            continue
        JournalDOIPrefix.objects.create(
            journal=journal,
            crossref_configuration_id=journal.crossref_configuration_id,
        )


class Migration(migrations.Migration):

    dependencies = [
        ("doi_manager", "0004_depositor_and_journal_doi_prefix"),
    ]

    operations = [
        migrations.RunPython(populate, migrations.RunPython.noop),
    ]
