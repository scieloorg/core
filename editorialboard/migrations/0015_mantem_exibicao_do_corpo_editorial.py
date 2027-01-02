from django.db import migrations

STD_ROLES = (
    "editor-in-chief",
    "executive editor",
    "associate editor",
    "technical team",
)


def keep_current_display(apps, schema_editor):
    """
    Até aqui o site mostrava os membros cadastrados quando havia algum com
    papel, exceto se um deles não tivesse pesquisador (o erro levava à página
    do site clássico). Mantém o que cada periódico já mostra.
    """
    RoleEditorialBoard = apps.get_model("editorialboard", "RoleEditorialBoard")
    SciELOJournal = apps.get_model("journal", "SciELOJournal")
    with_role = RoleEditorialBoard.objects.filter(
        role__isnull=False, editorial_board__journal__isnull=False
    )
    journals = with_role.filter(role__std_role__in=STD_ROLES)
    failing = with_role.filter(editorial_board__researcher__isnull=True)
    SciELOJournal.objects.filter(
        journal__in=journals.values("editorial_board__journal")
    ).exclude(journal__in=failing.values("editorial_board__journal")).update(
        show_structured_editorial_board=True
    )


class Migration(migrations.Migration):

    dependencies = [
        ("editorialboard", "0014_journalproxyeditorialboard"),
        ("journal", "0065_separa_formularios_de_journal"),
    ]

    operations = [
        migrations.RunPython(keep_current_display, migrations.RunPython.noop),
    ]
