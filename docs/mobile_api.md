# Mobile stock API (v1)

Base path: `/api/mobile/v1/`. JSON in, JSON out. Everything except `login/` needs the header `Authorization: Token <token>`.
A box's QR code contains its box code (for example `BX-2026-00012`). A location QR can hold `Room / Label` (for example `CR1 / R1-B2`) or the location id.

Errors always look like `{"detail": "...", "error_code": "..."}`. Book in/out/write-off return HTTP 200 with a result per item, so one bad scan never blocks the rest.

| Method and path | Purpose |
|---|---|
| `POST login/` `{username, password}` | returns `token`, the user, what they `can` do, and `config` (label size, stale days) |
| `POST logout/` | forget the token |
| `GET me/` | the same profile as login |
| `GET boxes/<code>/` | scan a box: status, variety, grade, stems, planting/harvest week, location, customer, `allowed` actions, last 20 events |
| `GET locations/?room=&free=1` | cold-store locations with capacity, used and free |
| `GET stock/?location=&status=COLD_ROOM,ALLOCATED` | boxes in stock, for stock-taking (max 500) |
| `GET stock/summary/` | boxes per status, unsold in cold store, cold-room occupancy and temperature |
| `POST stock/in/` | book in. `{code, location, note?, client_ref?}` or `{items: [...]}`. A boxed box enters the cold store (and is allocated to a waiting order if one needs it). A box already stored is moved to the new location |
| `POST stock/out/` | book out. `{code, shipment?, order?, dispatch?, client_ref?}`. Allocates if needed (send `order`), loads onto `shipment`, and with `dispatch: true` dispatches |
| `POST stock/writeoff/` | `{code, reason, client_ref?}`. A reason is required |
| `GET orders/open/` | open orders with delivery date and allocation progress |
| `GET pick-list/?order=ORD-...` | lines and the allocated boxes with their locations |
| `GET shipments/open/` | shipments still to load |
| `POST shipments/<code>/dispatch/` | dispatch a shipment: every loaded box becomes Dispatched |

## Offline and retries
Send a unique `client_ref` (a UUID) with every scan. If the phone retries after a lost response, the server answers `"duplicate": true` and does not apply it twice. Queue scans offline and send them as a batch of up to 200 `items`.

## Example
```
curl -X POST https://erp.example.com/api/mobile/v1/stock/in/ -H "Authorization: Token $T" -H "Content-Type: application/json" \
     -d '{"items":[{"code":"BX-2026-00012","location":"CR1 / R1-B2","client_ref":"7c1d..."}]}'
```
Response: `{"ok": true, "results": [{"code": "BX-2026-00012", "ok": true, "duplicate": false, "box": {...}}]}`

Common `error_code` values: `box_not_found`, `location_not_found`, `location_full`, `wrong_status`, `not_allocated`, `shipment_required`, `shipment_not_found`, `wrong_customer`, `nothing_to_do`, `forbidden`, `bad_credentials`.
Permissions: booking in, out and writing off need the role permission to change boxes (Packhouse Supervisor, Cold Store Clerk, Sales Officer, Export Officer).

## Added in v1.7 (the FloraERP Scan phone app)
| Method and path | Purpose |
|---|---|
| `GET lookups/` | grades, reject reasons, box types, cold rooms, locations, treatment kinds and today (Week · Day), for the phone's pick lists and offline use |
| `GET boxes/<code>/` | now also `trace` (shipment, order, cold store, grade, harvest batch, block, planting, variety, farm, site), up to 50 `events` with a `when` label, and `changes` (who changed the box, what and why) |
| `POST boxes/<code>/reprint/` | `{reason?}` flags the label for reprinting; it shows under Box labels on the website |
| `GET plantings/<code>/` | a planting by its code (bed tag): today's status (due, overdue, cut), expected stems, last batch, pre-harvest blocks, recent batches |
| `GET harvest/day/?day=YYYY-MM-DD` | plantings to cut (overdue first) and batches of the last 14 days with stems still to pack |
| `POST harvest/` | record a batch: `{planting, stems, day?, notes?, client_ref?, pack?, grades:[{grade, stems}], rejected?, reject_reason?, box_type?, bunches_per_box?, stems_per_bunch?, location?}`. With `pack: true` it is graded and boxed in the same step, exactly like Harvest & pack |
| `GET batches/<code>/` | a harvest batch: stems, still to pack, graded per grade with the box codes, its change history |
| `POST batches/<code>/pack/` | grade and box stems of a batch that are not packed yet (the packhouse on its own). Same packing fields as `harvest/` |
| `GET rooms/` | cold rooms with range, occupancy and the last reading (in range or not) |
| `POST temperature/` | `{room, temperature_c, humidity_pct?}`; the answer says whether it is in range |
| `POST treatments/` | `{planting, kind, product, dose?, pre_harvest_interval_days?, notes?}`; blocks harvests of that planting until it is safe |
| `POST stocktake/` | `{location, codes:[...], fix?}` compares a counted rack with the system: `ok`, `missing`, `elsewhere`, `unknown`; `fix: true` moves the boxes found here into this rack |
| `GET shipments/<code>/` | a shipment's load per variety and grade, for checking the truck |

`harvest/` and `batches/<code>/pack/` also take `client_ref`, so a batch sent again after a lost connection is not saved twice.
New `error_code` values: `planting_not_found`, `batch_not_found`, `future_day`, `reason_required`, `grade_not_found`, `nothing_to_pack`, `room_not_found`, `bad_number`, `bad_kind`, `product_required`, `not_allowed` (for example, a planting inside its pre-harvest interval).

## QR tags
Every QR holds a link, `https://<server>/s/?c=<code>`: an ordinary phone camera opens the record on the website (after signing in), and FloraERP Scan reads the code out of the link. The API accepts the link or the bare code anywhere a code is asked for. Labels printed before v1.7.1 hold the bare code and still work in the app. Print the tags from the website:
- `/qr/locations/` cold-store racks and bays (QR holds `Room / Label`); button on Cold Store → Storage Locations
- `/qr/plantings/` bed tags (QR holds the planting code); button on Production → Plantings
- `/qr/batches/?day=YYYY-MM-DD` crate tags for the day's harvest batches (QR holds the batch code); button on Harvest → Harvests

## Added in v1.8 (box numbers and labels on the phone)
| Method and path | Purpose |
|---|---|
| `POST harvest/`, `POST batches/<code>/pack/` | the answer now carries `labels`: one per new box, with everything printed on the label and `qr` (the link the QR holds). A resend with the same `client_ref` returns the same box numbers |
| `GET labels/?codes=BX-1,BX-2` · `?batch=HB-…` · `?pending=1` | labels to print, and `size_mm` (the label size set on the server). `pending` = boxes whose label is missing or out of date |
| `POST labels/printed/` | `{codes:[...]}` marks those labels printed, as the website's "Mark as printed" does |
`harvest/day/`, `batches/<code>/` and `plantings/<code>/` include the variety's `stems_per_bunch`, so the phone can turn "boxes made" into stems.
