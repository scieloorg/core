from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("journal", "0064_authorinstructionshtml"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="journalproxyadminonly",
            options={
                "verbose_name": "Control Data",
                "verbose_name_plural": "Control Data",
            },
        ),
        migrations.AlterModelOptions(
            name="journalproxyeditor",
            options={
                "verbose_name": "Journal Profile",
                "verbose_name_plural": "Journals",
            },
        ),
        migrations.AlterModelOptions(
            name="journalproxypanelinstructionsforauthors",
            options={
                "verbose_name": "Instructions for Authors",
                "verbose_name_plural": "Instructions for Authors",
            },
        ),
        migrations.AlterModelOptions(
            name="journalproxypanelpolicy",
            options={
                "verbose_name": "Policies",
                "verbose_name_plural": "Policies",
            },
        ),
        migrations.AddField(
            model_name="scielojournal",
            name="show_structured_author_instructions",
            field=models.BooleanField(
                default=False,
                help_text="If unchecked, the website shows the page collected from the classic website",
                verbose_name="Show the instructions by topic on the website",
            ),
        ),
        migrations.AddField(
            model_name="scielojournal",
            name="show_structured_editorial_board",
            field=models.BooleanField(
                default=False,
                help_text="If unchecked, the website shows the page collected from the classic website",
                verbose_name="Show the member records on the website",
            ),
        ),
    ]
