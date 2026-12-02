from django.db import migrations, models


def codes(apps, schema_editor):
    """Give every existing harvest its batch code, in the order they were recorded."""
    Harvest = apps.get_model("production", "Harvest")
    seen = {}
    for h in Harvest.objects.order_by("harvested_on", "pk"):
        y, w, d = h.harvested_on.isocalendar()
        prefix = f"HB-{y % 100:02d}W{w:02d}-D{d}-"
        seen[prefix] = seen.get(prefix, 0) + 1
        Harvest.objects.filter(pk=h.pk).update(batch_code=f"{prefix}{seen[prefix]:02d}")


class Migration(migrations.Migration):

    dependencies = [
        ("production", "0003_harvestforecast_auto_planting_plants_required_and_more"),
        ("farm", "0005_variety_harvest_interval_days"),
    ]

    operations = [
        migrations.AddField(
            model_name="planting",
            name="harvest_interval_days",
            field=models.PositiveIntegerField(blank=True, help_text="Leave empty to use the variety's setting.", null=True, verbose_name="Harvest every N days"),
        ),
        migrations.AddField(
            model_name="harvest",
            name="batch_code",
            field=models.CharField(blank=True, db_index=True, editable=False, max_length=24, verbose_name="Batch"),
        ),
        migrations.AlterField(
            model_name="harvest",
            name="harvested_on",
            field=models.DateField(verbose_name="Harvest day"),
        ),
        migrations.RunPython(codes, migrations.RunPython.noop),
    ]
