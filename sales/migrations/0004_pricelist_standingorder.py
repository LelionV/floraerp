import django.db.models.deletion
from django.db import migrations, models

TYPES = [("WHOLESALER", "Wholesaler"), ("RETAILER", "Retailer / supermarket"), ("AUCTION", "Auction"), ("FLORIST", "Florist / event")]
CURRENCIES = [("USD", "USD"), ("EUR", "EUR"), ("GBP", "GBP"), ("KES", "KES")]
DAYS = [(1, "Day 1 · Monday"), (2, "Day 2 · Tuesday"), (3, "Day 3 · Wednesday"), (4, "Day 4 · Thursday"), (5, "Day 5 · Friday"), (6, "Day 6 · Saturday"), (7, "Day 7 · Sunday")]


class Migration(migrations.Migration):

    dependencies = [
        ("farm", "0004_rename_min_stem_weght_g_grade_min_stem_weight_g"),
        ("sales", "0003_alter_order_requested_delivery"),
    ]

    operations = [
        migrations.CreateModel(
            name="PriceList",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=120)),
                ("customer_type", models.CharField(blank=True, choices=TYPES, help_text="Used when no customer is set.", max_length=12)),
                ("currency", models.CharField(choices=CURRENCIES, default="USD", max_length=3)),
                ("valid_from", models.DateField(blank=True, null=True, verbose_name="Valid from (week)")),
                ("valid_to", models.DateField(blank=True, null=True, verbose_name="Valid to (week)")),
                ("is_active", models.BooleanField(default=True)),
                ("notes", models.CharField(blank=True, max_length=200)),
                ("customer", models.ForeignKey(blank=True, help_text="Leave empty for a list that applies to everyone (or to a customer type).", null=True, on_delete=django.db.models.deletion.CASCADE, related_name="price_lists", to="sales.customer")),
            ],
            options={"ordering": ["name"]},
        ),
        migrations.CreateModel(
            name="PriceListItem",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("stem_length_cm", models.PositiveIntegerField(blank=True, help_text="Empty = any length", null=True)),
                ("price_per_stem", models.DecimalField(decimal_places=3, max_digits=8)),
                ("grade", models.ForeignKey(blank=True, help_text="Empty = any grade", null=True, on_delete=django.db.models.deletion.CASCADE, to="farm.grade")),
                ("price_list", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="items", to="sales.pricelist")),
                ("variety", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to="farm.variety")),
            ],
            options={"ordering": ["variety__name", "grade__name", "stem_length_cm"]},
        ),
        migrations.CreateModel(
            name="StandingOrder",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("code", models.CharField(blank=True, max_length=20, unique=True)),
                ("day_no", models.PositiveSmallIntegerField(choices=DAYS, default=1, verbose_name="Delivery day")),
                ("every_weeks", models.PositiveSmallIntegerField(default=1, verbose_name="Every N weeks")),
                ("first_week", models.DateField(verbose_name="First week (Monday)")),
                ("last_week", models.DateField(blank=True, null=True, verbose_name="Last week (Monday)")),
                ("customer_po", models.CharField(blank=True, help_text="{week} is replaced by the week number, e.g. PO-{week}", max_length=40, verbose_name="Customer PO")),
                ("destination", models.CharField(blank=True, max_length=80)),
                ("delivery_instructions", models.TextField(blank=True)),
                ("order_status", models.CharField(choices=[("CONFIRMED", "Confirmed"), ("DRAFT", "Draft")], default="CONFIRMED", max_length=10, verbose_name="Orders are created as")),
                ("is_active", models.BooleanField(default=True, verbose_name="Active")),
                ("notes", models.TextField(blank=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("customer", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="standing_orders", to="sales.customer")),
            ],
            options={"ordering": ["customer__name", "day_no"]},
        ),
        migrations.CreateModel(
            name="StandingOrderLine",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("boxes", models.PositiveIntegerField(default=1)),
                ("stem_length_cm", models.PositiveIntegerField(blank=True, null=True)),
                ("bunches_per_box", models.PositiveIntegerField(default=10)),
                ("price_per_stem", models.DecimalField(blank=True, decimal_places=3, help_text="Empty = take it from the price list", max_digits=8, null=True)),
                ("grade", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="farm.grade")),
                ("standing_order", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="lines", to="sales.standingorder")),
                ("variety", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="farm.variety")),
            ],
        ),
        migrations.AddField(
            model_name="order",
            name="standing_order",
            field=models.ForeignKey(blank=True, editable=False, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="orders", to="sales.standingorder"),
        ),
    ]
