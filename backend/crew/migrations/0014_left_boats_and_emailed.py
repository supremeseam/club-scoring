from django.db import migrations, models


def keep_left_boat(apps, schema_editor):
    for su in apps.get_model("crew", "CrewSignup").objects.filter(left_boat__isnull=False):
        su.left_boats = [su.left_boat_id]
        su.save(update_fields=["left_boats"])


def restore_left_boat(apps, schema_editor):
    """Backwards there is room for one: the last in the list."""
    for su in apps.get_model("crew", "CrewSignup").objects.exclude(left_boats=[]):
        su.left_boat_id = su.left_boats[-1]
        su.save(update_fields=["left_boat"])


class Migration(migrations.Migration):
    """A sailor may leave more than one boat, so the one boat becomes a list. Nothing is lost: it is copied first."""

    dependencies = [
        ("crew", "0013_launch_fixes"),
    ]

    operations = [
        migrations.AddField(
            model_name="crewsignup",
            name="left_boats",
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name="crewsignup",
            name="skipper_emailed_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.RunPython(keep_left_boat, restore_left_boat),
        migrations.RemoveField(
            model_name="crewsignup",
            name="left_boat",
        ),
    ]
