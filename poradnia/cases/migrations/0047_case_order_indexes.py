from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("cases", "0046_alter_permissiongroup_options"),
    ]

    operations = [
        migrations.AddIndex(
            model_name="case",
            index=models.Index(
                fields=["last_action", "id"], name="case_last_action_idx"
            ),
        ),
        migrations.AddIndex(
            model_name="case",
            index=models.Index(fields=["last_send", "id"], name="case_last_send_idx"),
        ),
    ]
