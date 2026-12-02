import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("farm", "0004_rename_min_stem_weght_g_grade_min_stem_weight_g"),
    ]

    operations = [
        migrations.AddField(
            model_name="variety",
            name="harvest_interval_days",
            field=models.PositiveIntegerField(default=1, help_text="1 = cut every day, 2 = every other day, 3 = every third day ...",
                                              validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(30)],
                                              verbose_name="Harvest every N days"),
        ),
    ]
