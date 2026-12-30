from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("cases", "0047_case_order_indexes"),
    ]

    operations = [
        migrations.AddIndex(
            model_name="case",
            index=models.Index(fields=["created_on"], name="case_created_on_idx"),
        ),
    ]
