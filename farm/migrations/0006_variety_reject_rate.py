import django.core.validators
from decimal import Decimal
from django.db import migrations, models


def to_reject(apps, schema_editor):
    """Reject rate = 100 − the old success rate."""
    Variety = apps.get_model("farm", "Variety")
    for v in Variety.objects.all():
        v.reject_rate_pct = max(Decimal("0"), min(Decimal("99"), Decimal("100") - (v.success_rate_pct or Decimal("90"))))
        v.save(update_fields=["reject_rate_pct"])


def to_success(apps, schema_editor):
    Variety = apps.get_model("farm", "Variety")
    for v in Variety.objects.all():
        v.success_rate_pct = max(Decimal("1"), Decimal("100") - v.reject_rate_pct)
        v.save(update_fields=["success_rate_pct"])


class Migration(migrations.Migration):

    dependencies = [
        ("farm", "0005_variety_harvest_interval_days"),
    ]

    operations = [
        migrations.AddField(
            model_name="variety",
            name="reject_rate_pct",
            field=models.DecimalField(decimal_places=2, default=10, max_digits=5, verbose_name="Reject rate %",
                                      help_text="Share of stems cut that are expected to be rejected at grading. Used in the forecast, not to add plants.",
                                      validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(99)]),
        ),
        migrations.RunPython(to_reject, to_success),
        migrations.RemoveField(model_name="variety", name="success_rate_pct"),
        migrations.CreateModel(
            name="VarietyGrade",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("share_pct", models.DecimalField(decimal_places=1, max_digits=5, verbose_name="Share of sellable stems %",
                                                  validators=[django.core.validators.MinValueValidator(0), django.core.validators.MaxValueValidator(100)])),
                ("grade", models.ForeignKey(on_delete=models.deletion.CASCADE, related_name="variety_mix", to="farm.grade")),
                ("variety", models.ForeignKey(on_delete=models.deletion.CASCADE, related_name="grade_mix", to="farm.variety")),
            ],
            options={"ordering": ["variety__name", "-share_pct"], "unique_together": {("variety", "grade")}},
        ),
    ]
