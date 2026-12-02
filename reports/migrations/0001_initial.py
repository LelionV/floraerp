import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="SavedReport",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=120)),
                ("description", models.CharField(blank=True, max_length=240)),
                ("dataset", models.CharField(max_length=30)),
                ("dimensions", models.JSONField(blank=True, default=list, verbose_name="Group by")),
                ("measures", models.JSONField(blank=True, default=list, verbose_name="Numbers")),
                ("filters", models.JSONField(blank=True, default=list)),
                ("pivot", models.CharField(blank=True, max_length=30, verbose_name="Spread across columns")),
                ("sort", models.CharField(blank=True, choices=[("", "By the groupings"), ("desc", "Largest first"), ("asc", "Smallest first")], max_length=5)),
                ("period", models.CharField(choices=[("this_week", "This week"), ("next_week", "Next week"), ("last_week", "Last week"), ("next_4", "This + next 3 weeks"), ("last_4", "Last 4 weeks"), ("next_13", "Next 13 weeks"), ("last_13", "Last 13 weeks"), ("this_year", "This year to date"), ("fixed", "Fixed weeks")], default="next_4", max_length=12)),
                ("week_from", models.DateField(blank=True, null=True)),
                ("week_to", models.DateField(blank=True, null=True)),
                ("shared", models.BooleanField(default=True, verbose_name="Everyone can use it")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("created_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="saved_reports", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "ordering": ["name"],
                "permissions": [("run_reports", "Can open the reports")],
            },
        ),
    ]
