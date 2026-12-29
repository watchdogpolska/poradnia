from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("letters", "0022_alter_attachment_options_alter_letter_options"),
    ]

    operations = [
        migrations.AddIndex(
            model_name="letter",
            index=models.Index(
                fields=["created_on", "id"], name="letter_created_on_idx"
            ),
        ),
        migrations.AddIndex(
            model_name="letter",
            index=models.Index(
                fields=["created_by_is_staff", "created_on"],
                name="letter_staff_created_on_idx",
            ),
        ),
    ]
