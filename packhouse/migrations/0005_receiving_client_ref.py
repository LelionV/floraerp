from django.db import migrations, models

class Migration(migrations.Migration):
    dependencies = [("packhouse", "0004_box_label_printed_at_box_label_printed_for_and_more")]
    operations = [migrations.AddField("receiving", "client_ref", models.CharField(blank=True, db_index=True, editable=False, max_length=60))]
