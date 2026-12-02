# Desktop API (`/api/desktop/v1/`)

Used by the Flutter desktop app (`flora_desktop/`). Each endpoint calls the same function as the matching web page, so both apps
give the same answers. Sign in once, then send `Authorization: Token <token>`. Errors come back as `{"detail": "<message to show>"}`
with 400 (rule broken), 401 (not signed in), 403 (role can't), 404. Dates are ISO (`2026-11-03`); most also come with
`{"date", "label": "Week 45 · Day 2", "short": "W45 D2", "day": 2, "week": 45, "year": 2026}` (Day 1 = Monday).

| Method | Path | What | Same as web |
|---|---|---|---|
| POST | `auth/login/` `{username, password}` | token + profile | — |
| POST | `auth/logout/` | delete the token | — |
| GET | `me/` | user, roles, `modules` to show, `can` flags, company, settings | the menu |
| GET | `help/`, `help/<page>/` | i-button text | `erp/pagehelp.py` |
| GET | `lookups/` | customers, varieties, grades, plantings, locations, reject reasons | dropdowns |
| GET | `dashboard/` | charts, next deliveries, cold rooms | Overview |
| GET | `deliveries/?week=` | orders by Day 1–7 (also tops up standing orders) | Deliveries |
| GET / POST | `orders/` | list / create or update with lines (`reason` when updating) | New order, `save_order` |
| GET | `orders/<id>/`; POST `orders/<id>/allocate/` | detail; allocate from the cold store | Order page |
| GET | `availability/?date=&customer=&exclude_order=` | per variety: cut, rejects, sellable, booked, open, per grade, prices | order screen |
| POST | `orders/import/` multipart `file`, `confirm` 0/1, `allocate`, `duplicates` | check, then import | Import orders |
| GET | `orders/import/template/` | the Excel template | |
| GET | `standing-orders/`; POST `standing-orders/generate/` | list with coming weeks; create due orders | Standing orders |
| GET | `price-check/?customer=&date=` | price lists that apply | Customer prices |
| GET | `harvest/day/?day=` | Day 1–7 strip, plantings due / overdue / cut, recent batches | Harvest board |
| POST | `harvest/batch/` | record a batch and pack it, or pack an earlier one (`harvest`) | Harvest & pack |
| GET | `forecast/grade/?start=&weeks=&variety=` | cut, rejects, sellable, per grade forecast / booked / open / graded | Forecast |
| GET | `forecast/accuracy/?n=`; POST `forecast/apply-yield/` | accuracy; apply a suggested yield | Forecast → Accuracy |
| GET / POST | `forecast/grade-mix/` | reject rates and grade shares, learned figures; save | Grade mix |
| GET | `calendar/?start=&weeks=&show=a,b&variety=` | weeks × Day 1–7 events | Calendar |
| GET | `reports/`; `reports/<key>/?p=&...&format=xlsx`; `reports/custom/<id>/` | list, run, Excel | Reports |
| GET | `boxes/?status=&q=`; POST `boxes/<id>/move/` `{location}`; GET `trace/<code>/` | stock, move, trace | Boxes, Trace |
| GET | `history/` (modules) or `?module=` / `?label=&pk=` + `user, action, q, days, page` | change log | History |
| GET | `sop/?all=1&format=docx|md` | the generated SOP | SOP |
