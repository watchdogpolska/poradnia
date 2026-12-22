from django.conf import settings
from django.db import migrations

PERIODIC_TASKS = (
    {
        "name": "mcp-clear-expired-tokens",
        "task": "poradnia.mcp.tasks.clear_expired_tokens_task",
        "crontab": {"minute": "41", "hour": "2"},
        "description": "Nightly removal of expired OAuth tokens at 02:41",
    },
    {
        "name": "mcp-delete-old-uploads",
        "task": "poradnia.mcp.tasks.delete_old_uploads_task",
        "crontab": {"minute": "11", "hour": "*"},
        "description": "Hourly removal of files uploaded but not sent in a letter",
    },
)


def add_periodic_tasks(apps, schema_editor):
    CrontabSchedule = apps.get_model("django_celery_beat", "CrontabSchedule")
    PeriodicTask = apps.get_model("django_celery_beat", "PeriodicTask")

    for task in PERIODIC_TASKS:
        schedule, _ = CrontabSchedule.objects.get_or_create(
            day_of_week="*",
            day_of_month="*",
            month_of_year="*",
            timezone=settings.TIME_ZONE,
            **task["crontab"],
        )
        PeriodicTask.objects.update_or_create(
            name=task["name"],
            defaults={
                "task": task["task"],
                "crontab": schedule,
                "interval": None,
                "args": "[]",
                "kwargs": "{}",
                "enabled": True,
                "description": task["description"],
            },
        )


def remove_periodic_tasks(apps, schema_editor):
    PeriodicTask = apps.get_model("django_celery_beat", "PeriodicTask")
    PeriodicTask.objects.filter(name__in=[t["name"] for t in PERIODIC_TASKS]).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("mcp", "0001_initial"),
        ("django_celery_beat", "0019_alter_periodictasks_options"),
    ]

    operations = [
        migrations.RunPython(add_periodic_tasks, remove_periodic_tasks),
    ]
