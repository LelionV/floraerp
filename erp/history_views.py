"""Change history inside each module: who changed what, when and why, read from the audit log.
Module history (/history/<module>/), one list (/m/<label>/history/) and one record (/m/<label>/<pk>/history/)."""
from datetime import date, timedelta
from django.apps import apps
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, render
from django.utils.text import slugify
from farm.utils import monday

# Child records whose changes belong with a parent's module (logged under their own verbose name).
CHILDREN = {"sales.order": ["sales.orderline"], "sales.pricelist": ["sales.pricelistitem"], "sales.standingorder": ["sales.standingorderline"],
            "packhouse.receiving": [], "coldstore.coldroom": []}
EXTRA = {"Sales & Orders": ["sales.orderline", "sales.pricelist", "sales.pricelistitem", "sales.standingorder", "sales.standingorderline"]}

def _name(label): return apps.get_model(label)._meta.verbose_name.title()

def _perm(label):
    app, m = label.split(".")
    return f"{app}.view_{m}"

def module_labels(title):
    from .views import MODULES
    return list(MODULES.get(title, [])) + EXTRA.get(title, [])

def module_slug(title): return slugify(title)

def _modules():
    from .views import MODULES
    return {module_slug(t): t for t in MODULES if t != "Administration"}

def apply_filters(qs, g):
    """Filters shared by the History pages and the desktop API: user, action, q (text), days."""
    if g.get("user"): qs = qs.filter(user__username=g["user"])
    if g.get("action") in ("CREATE", "UPDATE", "DELETE"): qs = qs.filter(action=g["action"])
    if g.get("q"): qs = qs.filter(Q(object_repr__icontains=g["q"]) | Q(changes__icontains=g["q"]) | Q(reason__icontains=g["q"]))
    days = int(g["days"]) if str(g.get("days", "")).isdigit() else 0
    if days: qs = qs.filter(at__date__gte=date.today() - timedelta(days=days))
    return qs

def scoped(user, module=None, label=None, pk=None):
    """Audit entries the user may see for a module slug, a model label, or one record. Raises PermissionDenied / Http404."""
    from audit.models import AuditLog
    from .views import MODULES
    if module:
        mods = _modules()
        if module not in mods: raise Http404
        labels = [l for l in module_labels(mods[module]) if user.has_perm(_perm(l))]
        if not labels: raise PermissionDenied
        return AuditLog.objects.filter(model_name__in={_name(l) for l in labels})
    if not label or (not any(label in v for v in MODULES.values()) and label not in sum(EXTRA.values(), [])): raise Http404
    if not user.has_perm(_perm(label)): raise PermissionDenied
    if pk is None: return AuditLog.objects.filter(model_name__in={_name(label)} | {_name(c) for c in CHILDREN.get(label, [])})
    obj = apps.get_model(label).objects.filter(pk=pk).first()
    cond = Q(model_name=_name(label), object_id=str(pk))
    code = getattr(obj, "code", None) if obj else None
    if code:
        for c in CHILDREN.get(label, []): cond |= Q(model_name=_name(c), object_repr__startswith=f"{code} ·")
    if label == "sales.pricelist" and obj:
        for c in CHILDREN.get(label, []): cond |= Q(model_name=_name(c), object_repr__startswith=f"{obj.name} ·")
    return AuditLog.objects.filter(cond)

def _render(request, qs, title, back, back_label, scope):
    g = request.GET
    users = sorted({u for u in qs.values_list("user__username", flat=True) if u})
    qs = apply_filters(qs, g)
    days = int(g["days"]) if g.get("days", "").isdigit() else 0
    page = max(int(g["page"]), 1) if g.get("page", "").isdigit() else 1
    rows = list(qs.select_related("user")[(page - 1) * 100: page * 100 + 1])
    return render(request, "history.html", {"rows": rows[:100], "more": len(rows) > 100, "page": page, "title": title, "back": back, "back_label": back_label,
                                            "users": users, "scope": scope, "q": g.get("q", ""), "days": days, "this_week": monday(date.today())})

@login_required
def module_history(request, slug):
    from audit.models import AuditLog
    mods = _modules()
    if slug not in mods: raise Http404
    title = mods[slug]
    labels = [l for l in module_labels(title) if request.user.has_perm(_perm(l)) or any(request.user.has_perm(_perm(p)) for p, c in CHILDREN.items() if l in c)]
    if not labels: raise PermissionDenied
    names = {_name(l) for l in labels}
    return _render(request, AuditLog.objects.filter(model_name__in=names), f"{title}: history", None, None, f"Every change in {title}")

@login_required
def list_history(request, label):
    from audit.models import AuditLog
    from .views import MODULES
    if not any(label in v for v in MODULES.values()) and label not in sum(EXTRA.values(), []): raise Http404
    if not request.user.has_perm(_perm(label)): raise PermissionDenied
    m = apps.get_model(label)
    names = {_name(label)} | {_name(c) for c in CHILDREN.get(label, [])}
    return _render(request, AuditLog.objects.filter(model_name__in=names), f"{m._meta.verbose_name_plural.title()}: history", f"/m/{label}/",
                   m._meta.verbose_name_plural.title(), f"Changes to {m._meta.verbose_name_plural}")

@login_required
def record_history(request, label, pk):
    from audit.models import AuditLog
    from .views import MODULES
    if not any(label in v for v in MODULES.values()) and label not in sum(EXTRA.values(), []): raise Http404
    if not request.user.has_perm(_perm(label)): raise PermissionDenied
    m = apps.get_model(label)
    obj = m.objects.filter(pk=pk).first()
    cond = Q(model_name=_name(label), object_id=str(pk))
    code = getattr(obj, "code", None) if obj else None
    if code:                                                       # lines print as "<parent code> · ..."
        for c in CHILDREN.get(label, []): cond |= Q(model_name=_name(c), object_repr__startswith=f"{code} ·")
    if label == "sales.pricelist" and obj:
        for c in CHILDREN.get(label, []): cond |= Q(model_name=_name(c), object_repr__startswith=f"{obj.name} ·")
    back = {"sales.order": f"/order/{pk}/", "sales.pricelist": "/price-lists/", "sales.standingorder": "/standing-orders/"}.get(label, f"/m/{label}/")
    return _render(request, AuditLog.objects.filter(cond), f"History of {obj or f'{m._meta.verbose_name} #{pk} (deleted)'}", back, "Back", "One record")

def nav_link(title, user):
    """('/history/<slug>/', 'History') when the user may see anything in the module."""
    if title == "Administration": return None
    if any(user.has_perm(_perm(l)) for l in module_labels(title)): return (f"/history/{module_slug(title)}/", "History")
    return None
