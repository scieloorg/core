import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("editorialboard", "0012_editorialboardhtml"),
        ("journal", "0064_authorinstructionshtml"),
    ]

    operations = [
        migrations.RenameField(
            model_name="editorialboardhtml",
            old_name="edboard_html",
            new_name="extracted_html",
        ),
        migrations.AlterField(
            model_name="editorialboardhtml",
            name="extracted_html",
            field=models.TextField(
                blank=True, null=True, verbose_name="Extracted HTML"
            ),
        ),
        migrations.AlterField(
            model_name="editorialboardhtml",
            name="scielo_journal",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="%(class)s",
                to="journal.scielojournal",
                verbose_name="SciELO Journal",
            ),
        ),
    ]
