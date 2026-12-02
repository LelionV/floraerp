"""The SOP page and its Word / Markdown downloads, generated from erp/sop.py for the signed-in user."""
from datetime import date
from pathlib import Path
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import render
from .sop import build, markdown

IMAGES = Path(__file__).resolve().parent / "sop_images"

@login_required
def sop(request):
    s = build(request.user, everything=request.GET.get("all") == "1")
    return render(request, "sop/sop.html", {"sop": s})

@login_required
def sop_download(request, fmt):
    s = build(request.user, everything=request.GET.get("all") == "1")
    name = f"FloraERP-SOP-{date.today():%Y%m%d}"
    if fmt == "md":
        r = HttpResponse(markdown(s), content_type="text/markdown; charset=utf-8")
        r["Content-Disposition"] = f'attachment; filename="{name}.md"'
        return r
    from .docx import Doc
    d = Doc()
    d.title(s["title"])
    d.meta(f"Version {s['version']} · generated {s['generated']} · for {s['for']}")
    for sec in s["sections"]:
        d.h1(sec["title"])
        if sec["lead"]: d.para(sec["lead"])
        if sec["diagram"] and (IMAGES / f"{sec['diagram']}.png").exists(): d.image((IMAGES / f"{sec['diagram']}.png").read_bytes())
        for p in sec["parts"]:
            if p["title"]: d.h2(p["title"])
            d.steps(p["steps"])
            if p["note"]: d.note(p["note"])
    if s["menus"]:
        d.h1("Your menus")
        d.bullets([f"{t}: {', '.join(items)}" for t, items in s["menus"]])
    d.h1("Page by page")
    d.para("The same text as each page's i button.")
    for p in s["pages"]:
        d.h2(p["title"]); d.para(p["purpose"]); d.steps(p["steps"])
        if p["fields"]: d.bullets([f"{k}: {v}" for k, v in p["fields"]])
        if p["tips"] or p["mistakes"]: d.bullets(p["tips"] + [f"Watch out: {t}" for t in p["mistakes"]])
    r = HttpResponse(d.save(), content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    r["Content-Disposition"] = f'attachment; filename="{name}.docx"'
    return r
