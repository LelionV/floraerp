"""Harvest and pack in one step: record the cut, receive it at the packhouse, grade it and box it,
optionally straight into the cold store. The packhouse screens still work on their own for harvests packed later."""
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from audit.context import audit_ctx

def unpacked(harvest):
    """Stems of a harvest not yet received at the packhouse."""
    got = harvest.receipts.aggregate(t=Sum("stems_received"))["t"] or 0
    return max(harvest.stems - got, 0)

def boxes_for(stems, stems_per_bunch, bunches_per_box):
    """Split stems into box sizes: [bunches, ...] full boxes then one part box; and the loose stems left over."""
    bunches, loose = divmod(stems, stems_per_bunch)
    full, rest = divmod(bunches, bunches_per_box)
    return [bunches_per_box] * full + ([rest] if rest else []), loose

@transaction.atomic
def harvest_and_pack(user, *, planting=None, harvested_on=None, stems=0, notes="", harvest=None, pack=True, rejected=0, reject_reason=None,
                     grades=(), box_type="HB", bunches_per_box=10, stems_per_bunch=None, location=None, reason="", client_ref=""):
    """Create a harvest (or pack an existing one) and, with pack=True, its receipt, gradings and boxes.
    grades: [(Grade, stems)]. Returns a summary dict. Raises ValueError with a readable message."""
    from packhouse.models import Box, Grading, Receiving
    from .models import Harvest
    with audit_ctx(user, reason or ("Harvested and packed" if pack else "Harvest recorded")):
        if harvest is None:
            if not planting or not harvested_on: raise ValueError("Choose the planting and the harvest day.")
            if stems <= 0: raise ValueError("Enter the stems cut.")
            harvest = Harvest(planting=planting, harvested_on=harvested_on, stems=stems, notes=notes, recorded_by=user, client_ref=client_ref)
            try: harvest.clean()
            except ValidationError as e: raise ValueError(" ".join(e.messages))
            harvest.save()
        out = {"harvest": harvest, "receiving": None, "boxes": [], "loose": 0, "stored": 0, "not_stored": 0, "allocated": 0}
        grades = [(g, int(s)) for g, s in grades if g and int(s or 0) > 0]
        if not pack or not (grades or rejected): return out
        left = unpacked(harvest)
        graded = sum(s for _, s in grades)
        if graded + rejected > left:
            raise ValueError(f"Graded ({graded:,}) plus rejected ({rejected:,}) is more than the {left:,} stems of this harvest still to pack.")
        rec = Receiving.objects.create(harvest=harvest, stems_received=graded + rejected, stems_rejected=rejected,
                                       reject_reason=reject_reason if rejected else None, received_by=user, client_ref=client_ref)
        out["receiving"] = rec
        spb = int(stems_per_bunch or harvest.planting.variety.stems_per_bunch or 10)
        bpb = max(int(bunches_per_box or 10), 1)
        for grade, s in grades:
            gr = Grading.objects.create(receiving=rec, grade=grade, stems=s)
            sizes, loose = boxes_for(s, spb, bpb)
            out["loose"] += loose
            for n in sizes:
                out["boxes"].append(Box.objects.create(grading=gr, box_type=box_type, bunches=n, stems_per_bunch=spb))
        if location:
            for b in out["boxes"]:
                b.location = location
                try:
                    b.move("COLD_ROOM", user, "Packed straight into the cold store")
                    out["stored"] += 1
                    b.refresh_from_db()
                    out["allocated"] += b.status == "ALLOCATED"
                except ValueError:
                    b.location = None
                    out["not_stored"] += 1
        return out
