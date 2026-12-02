from django.db.models.signals import post_save
from farm.models import Variety
from .forecast import rebuild
from .models import Planting

def planting_saved(sender, instance, raw=False, **kw):
    if not raw: rebuild(instance)

def variety_saved(sender, instance, raw=False, created=False, **kw):
    if raw or created: return
    for p in instance.plantings.exclude(stage="RETIRED"): rebuild(p)

post_save.connect(planting_saved, sender=Planting)
post_save.connect(variety_saved, sender=Variety)
