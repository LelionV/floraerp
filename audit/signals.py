from django.db.models.signals import post_delete, post_save, pre_save
from .context import current
from .models import AuditLog

TRACKED = {"farm", "production", "packhouse", "sales", "exports", "coldstore"}
SKIP = {"BoxEvent", "TemperatureReading"}

def tracked(s): return s._meta.app_label in TRACKED and s.__name__ not in SKIP

def vals(o):
    return {f.name: "" if getattr(o, f.attname) is None else str(getattr(o, f.attname)) for f in o._meta.concrete_fields}

def log(instance, action, changes):
    c = current.get()
    AuditLog.objects.create(user=c["user"], action=action, model_name=instance._meta.verbose_name.title(),
                            object_id=instance.pk, object_repr=str(instance)[:200], reason=c["reason"], changes=changes)

def before(sender, instance, raw=False, **kw):
    if raw or not tracked(sender) or getattr(instance, "auto", False): return
    old = sender.objects.filter(pk=instance.pk).first() if instance.pk else None
    instance._audit_old = vals(old) if old else None

def after(sender, instance, created, raw=False, **kw):
    if raw or not tracked(sender) or getattr(instance, "auto", False): return
    new, old = vals(instance), getattr(instance, "_audit_old", None)
    if created or old is None:
        log(instance, "CREATE", "\n".join(f"{k}: {v}" for k, v in new.items() if v))
    else:
        diff = [f"{k}: {old[k] or '—'} → {v or '—'}" for k, v in new.items() if old.get(k) != v]
        if diff: log(instance, "UPDATE", "\n".join(diff))

def gone(sender, instance, **kw):
    if tracked(sender) and not getattr(instance, "auto", False): log(instance, "DELETE", "\n".join(f"{k}: {v}" for k, v in vals(instance).items() if v))

pre_save.connect(before); post_save.connect(after); post_delete.connect(gone)
