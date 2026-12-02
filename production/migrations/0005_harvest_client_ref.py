from django.db import migrations, models

class Migration(migrations.Migration):
    dependencies = [("production", "0004_harvest_batches")]
    operations = [migrations.AddField("harvest", "client_ref", models.CharField(blank=True, db_index=True, editable=False, max_length=60))]
