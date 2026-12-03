# Tallinn Transport plugin: implementation plan

Plan for the `tallinn_transport` plugin described in [README.md](README.md).
The requirements come from the README; the decisions below were agreed in the
planning interview (2026-12-02) and take precedence where they refine or
deviate from the README.

## 1. Decisions (interview log)

| # | Topic | Decision |
|---|-------|----------|
| D1 | Data source | Download the two bulk data files the TTP website itself loads (`data/routes.txt`, `data/stops.txt`) instead of scraping HTML pages. Use a browser User-Agent and 0.5–2 s between requests, as the README asks. |
| D2 | Data refresh | Check for new data at most **once per 24 h**, from the plugin refresh cycle, with a conditional GET (`If-None-Match`/`If-Modified-Since`). Re-import only when the data changed. Also runs when the DB is empty (first settings-page open). |
| D3 | Route directions | The direction drop-down shows only the **main directions** (e.g. `Vana-Pääsküla - Viru - Viimsi` and the reverse). On screen, trips from **every variant** of the route that serves the chosen departure→destination stop pair are merged, so short-turn trips are included. |
| D4 | Settings data | Add a small generic **JSON API route** to the core plugin blueprint. The settings form fetches drop-down options from it in cascade. |
| D5 | Time window | Each column starts with the **most recent past departure** (struck through), followed by upcoming departures. |
| D6 | Day rollover | When today's departures run out, continue with the **next service day's** departures (its own weekday/Saturday/Sunday-holiday timetable) after a "Tomorrow"/"Homme" separator row. |
| D7 | 1-route header | With one configured route, **one header spans the full width**. The 3 columns below show consecutive departures (column 1 rows 1..N, column 2 N+1..2N, …). |
| D8 | Footer | Small one-line footer: `Updated HH:MM`, plus a warning when local data is stale or past its validity period. |
| D9 | Orientation | **Landscape only.** Portrait must not crash (it renders the same layout in the narrower box), but it is not designed for. |
| D10 | Language | **Selectable EN/ET** for screen and settings labels, like the Weather plugin. Stop and route names stay as in the TTP data (Estonian). |
| D11 | No service | If a column has no departures in the next 24 h, show `No departures until <weekday HH:MM>`, then the next available departures (looking up to 7 days ahead). |
| D12 | Night buses (2026-12-03) | **Night buses 91–96 are excluded altogether.** Parsing still recognizes them (bus routes 90–99 → `nightbus`), but they are not imported into the DB, not offered in the settings, and have no pictogram. This replaces the README's "night bus" option and resolves the open question of which nights they run (§12.1). |

Decided without asking (sensible defaults, easy to change):

- The destination-stop drop-down lists only the stops **after** the chosen departure stop in that direction.
- Settings store **stop IDs** (stable across data updates), not names. If a stored ID disappears after a data update, the column shows "Stop not found, please reconfigure".
- Transport icons are our own simple monochrome pictograms (the panel is black/white). TTP artwork is not copied.
- The SQLite DB lives in `src/plugins/tallinn_transport/cache/`, which is gitignored.
- No new Python dependencies: `sqlite3` is stdlib, and `requests` is already used.

## 2. TTP data source (verified 2026-12-02)

The TTP site runs on the stops.lt engine (also used in Riga, Vilnius and other cities). All
timetable data comes from two UTF-8 (with BOM) `;`-separated files:

| URL | Size | Content |
|-----|------|---------|
| `https://transport.tallinn.ee/data/routes.txt` | ~360 KB (~69 KB gzip) | All routes, variants, stop sequences and **encoded timetables** |
| `https://transport.tallinn.ee/data/stops.txt`  | ~210 KB | ~3750 stops: ID, coordinates, name |

Both are served with `ETag` and `Last-Modified` (Cloudflare-cached), so the daily check
is usually a `304 Not Modified`. Harju County routes are **not** in `routes.txt`, so
no filtering is needed for them (the README's Harju exclusion holds by construction).

### 2.1 `stops.txt`

Header: `ID;SiriID;Lat;Lng;Stops;Name;Info;Street;Area;City;…`

- Empty `Name` inherits the previous row's name. The same stop name has several
  platform IDs (`04401-1`, `04402-1`, …), one per side of the street or direction.
- Rows whose ID starts with `a` (e.g. `a21302-1`) are aggregate "stations". Skip them.

### 2.2 `routes.txt`

Header: `RouteNum;Authority;City;Transport;Operator;ValidityPeriods;SpecialDates;RouteTag;RouteType;Commercial;RouteName;Weekdays;Streets;RouteStops;RouteStopsPlatforms;…`

- **Empty fields inherit** from the previous route row (`RouteNum`, `Authority`,
  `Transport`, `Operator`, …). A field value of `0` means "explicitly empty".
- **SpecialDates block** (first rows, `Authority == "SpecialDates"`):
  - Rows with a `RouteNum` define a **named date set**: delta-encoded day numbers
    (days since 1970-01-01, deltas inherit when empty, e.g. set `1` contains
    `20811` = 2026-12-24, a national holiday).
  - Rows **without** a `RouteNum` define `specialWeekdays`. Every date in the row
    gets the weekday given in the `Weekdays` column (e.g. a holiday → `7`, a
    swapped working day → `1`).
  - Route rows reference date sets in their `SpecialDates` column (e.g. route 1: `1,7`).
- **Route variant rows**: `RouteType` is the variant tag (`a-b`, `b-a`, `a-b1`,
  `b1-a`, `a1-b`, `dp-a`, `a-c`, …). `RouteName` is the direction name,
  `RouteStops` is a comma-separated list of stop IDs.
- **Each variant row is followed by one encoded timetable line.**
- **Transport** values: `bus`, `trol`, `tram`. **Night buses** are `bus` routes
  numbered **90–99** (the site's `ti.transportRoutes` rule for `tallinna-linn`;
  currently 91–96). They are parsed but not imported (D12).

### 2.3 Timetable encoding (port of `ti.explodeTimes`, `JS/ti.js`)

Comma-separated fields, in this order:

1. **Trip start times** at the first stop: cumulative signed deltas in minutes,
   ending at the first empty field. A `+0…`/`-0…` prefix marks low-floor or bicycle
   trips (ignore it). Tallinn fix: if the *first* value is ≥ 1440, subtract 1440.
2. **valid_from** per trip: pairs `day,count`. An empty count means "all remaining trips".
3. **valid_to** per trip: same run-length format.
4. **weekdays** per trip: same format, with values like `12345`, `6`, `7`, `1234567`.
5. (`TripIds` sections exist only when the header has a `TRIPIDS` column. Tallinn
   currently has none, but the decoder must handle them.)
6. **Travel times**: for every following stop, the time from the previous stop as
   pairs `delta,count`. `dt` starts at 5 for each stop row, `dt += delta - 5`, and
   applies to `count` trips (empty means all remaining). The time at stop *s*, trip *j* is
   `times[s-1][j] + dt`.

The result is a `stops × trips` matrix of minutes after midnight, which gives both
departures and arrivals.

A prototype decoder was checked against live data: route 1 `a-b` (37 stops, 175
trips, weekday codes `12345/6/7`) gives weekday 05:25 → 05:26 at the next stop,
and tram T1 05:20 → 05:20. During implementation, cross-check a few
stops against the website (step 1 in §9).

### 2.4 Day type resolution (confirmed in spike S1, see §12)

Implemented in `ttp_parse.py` (`service_weekday`, `variant_weekday`, `trip_runs`,
`serves`). For a service date `d` (day number since the epoch):

1. **Service weekday:** `7` if `d` is a holiday, otherwise `d.isoweekday()`. Holidays are the
   site's hard-coded Estonian list (`dijkstra.js`: 01-01, 02-24, 05-01, 06-23,
   06-24, 08-20, 12-24, 12-25, 12-26) plus the data's date set `1` (currently
   2026-12-24/25/26, 2027-01-01, 02-24, 05-01).
2. **Route-level `SpecialDates`** are `setId,weekday` pairs (e.g. `1,7` on most
   routes, `1,0` on night bus 91). If `d` is in the set, `0` means the variant does
   not run that day, `*` means use the service weekday, and any other digit is used as the
   weekday. (The site's planner overwrites a non-`0` digit with the service weekday.
   For current data both readings give the same result.)
3. **A trip runs** if `valid_from ≤ d` and (`valid_to == 0` or `d ≤ valid_to`)
   (inclusive bounds), and the weekday digit is in the trip's `weekdays`. A
   `weekdays` value starting with `0` (`0n`) means every n-th day counted from
   `valid_from`. `valid_from > 40000` marks private trips, which fall out naturally.
4. **A negative time** at a stop means the trip does not serve it (e.g. T5 trips
   ending one stop early). A trip qualifies for a departure→destination pair only
   if it serves both.
5. Times ≥ 1440 belong to the **previous** service day (night buses after midnight;
   the max in current data is 24:59). When computing "now", also include
   yesterday's trips with times ≥ 1440.
6. Route-level `Weekdays` (e.g. `1234567z`) and `ValidityPeriods` (one "valid
   from" date per weekday column) are display metadata only and are not used for filtering.
   The `z` flag is never read by the site.

## 3. Module layout

```
src/plugins/tallinn_transport/
├── README.md               # requirements (existing)
├── PLAN.md                 # this file
├── plugin-info.json        # {"display_name": "Tallinn Transport", "id": "tallinn_transport", "class": "TallinnTransport"}
├── icon.png                # plugin icon for the web UI
├── tallinn_transport.py    # TallinnTransport(BasePlugin): generate_image, generate_settings_template, handle_api
├── ttp_fetch.py            # TTPData: download (browser UA, conditional GET, 0.5–2 s pacing), ensure_data, status
├── ttp_parse.py            # stops.txt / routes.txt parsing, field inheritance, explode_times decoder
├── ttp_db.py               # SQLite schema, atomic import, read queries for API + schedule
├── ttp_schedule.py         # day types, variant merging, departure/arrival window (pure functions)
├── ttp_render.py           # Pillow rendering (headers, columns, footer)
├── i18n.py                 # EN/ET labels + weekday names
├── settings.html           # settings form (language, font size, data status, 1–3 route blocks)
├── tools/verify_siri.py    # dev-only: compare decoded timetables with TTP's SIRI feed (spike S1)
├── tools/make_fixtures.py  # dev-only: build tests/fixtures/ttp/ from a live data download
├── tools/settings_ui/      # dev-only: headless Chrome check of the settings form
├── tools/preview.py        # dev-only: render sample screens to PNG
├── ttp_icons.py            # transport pictograms drawn with Pillow (also builds icon.png)
└── cache/                  # ttp.sqlite, state.json, raw routes.txt/stops.txt (gitignored)
```

Core changes, kept small and generic:

- `src/plugins/base_plugin/base_plugin.py`: add `handle_api(self, action, args, method)`.
  The default raises `NotImplementedError`, which the route maps to 404.
- `src/blueprints/plugin.py`: add
  `@plugin_bp.route('/plugin/<plugin_id>/api/<action>', methods=['GET', 'POST'])`.
  It resolves the plugin through `get_plugin_instance` and returns `jsonify(plugin.handle_api(...))`,
  with errors as JSON plus a status code.
- `.gitignore`: add `src/plugins/tallinn_transport/cache/`.
- `docs/building_plugins.md`: one short section on `handle_api`.

Keep heavy work lazy: import `sqlite3`/parsing modules inside functions where it
helps Pi Zero startup time (see the Pi Zero notes in the repo docs).

## 4. Local storage (SQLite), implemented in `ttp_db.py`

The schema follows the settings hierarchy (transport → route → direction → stops),
so each drop-down is a single indexed query. The database is **read-only after
import**: download bookkeeping lives in `cache/state.json` (§5), not in the DB.

```sql
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
  -- schema_version, imported_at, valid_until, stop/route/variant counts,
  -- <file>_last_modified of the source files

CREATE TABLE stops (id TEXT PRIMARY KEY, siri_id TEXT, name TEXT NOT NULL, lat REAL, lng REAL);

CREATE TABLE routes (
  id INTEGER PRIMARY KEY, transport TEXT NOT NULL,   -- 'bus' | 'trol' | 'tram' | 'nightbus'
  num TEXT NOT NULL, sort_key TEXT NOT NULL,         -- natural sort: 2 < 10 < 24 < 24A
  UNIQUE (transport, num));

CREATE TABLE variants (
  id INTEGER PRIMARY KEY, route_id INTEGER NOT NULL, seq INTEGER NOT NULL,
  tag TEXT NOT NULL,            -- 'a-b', 'a-b1', 'dp-a', …
  name TEXT NOT NULL,           -- 'Vana-Pääsküla - Viru - Viimsi'
  direction TEXT NOT NULL,      -- tag of the main direction it belongs to
  is_main INTEGER NOT NULL,
  weekdays TEXT,                -- route-level, informational
  special_dates TEXT,           -- 'set,weekday' pairs, per variant (the field inherits row to row)
  boarding TEXT,                -- e/x boarding flags per stop, '' if none
  times_enc TEXT NOT NULL);     -- encoded timetable line

CREATE TABLE variant_stops (variant_id INTEGER, seq INTEGER, stop_id TEXT, PRIMARY KEY (variant_id, seq));
CREATE TABLE special_dates (set_id TEXT, day INTEGER, PRIMARY KEY (set_id, day));
CREATE TABLE special_weekdays (day INTEGER PRIMARY KEY, weekday INTEGER);  -- stored, not applied (§12)
```

`TTPStore` queries: `routes(transport)`, `directions(transport, num)`,
`stops(transport, num, direction)`, `variants_for_pair(transport, num, from, to)`
(all variants where *from* comes before *to*), `route_name`, `stop_names`,
`special_dates`, `meta`, `is_ready`. Each call opens its own short-lived read-only
connection.

**Why the timetables are stored encoded:** fully decoded they would be about 1 M rows. The encoded
line is the complete local copy, including every arrival time, so the README requirement is met.
`decode_variant(times_enc, stop_count)` is `lru_cache`d and keyed on the encoded line
itself, so a data update can never serve a stale decode. Live data gives a **1.0 MB** DB.

**Main direction assignment** (`ttp_parse.assign_directions`): the `a-b` and `b-a`
variants are the main directions. Every other variant joins the main direction it
shares the longest ordered run of stop IDs with (LCS). Opposite directions use
different platform IDs and share at most a terminal, so a variant overlapping no
main direction by 2+ stops becomes a main direction itself. On live data the
choice is clear-cut: each non-main variant overlaps one direction by ≥2 stops and
the other by ≤1. Branch `a-c` variants (routes 27, 61) and route 9's alternate-path
`a-b1` merge into `a-b`. Stops that exist only on a branch or detour are therefore
not offered in the stop drop-downs, which list the main variant's stops.

**Atomic import:** `build_db` parses both files, decodes every timetable once to
validate it (and to compute `valid_until`), refuses data below sanity limits (100 stops,
10 routes), writes `cache/ttp.sqlite.tmp`, then `os.replace()`s it over
`ttp.sqlite`. A failed import leaves the old DB untouched.

## 5. Data refresh flow, implemented in `ttp_fetch.py`

`TTPData(cache_dir).ensure_data(max_age=24h, force=False)`, serialized by a module lock:

1. If the DB is ready and not `force`, return if `now - last_check < max_age`, or if the
   last attempt failed less than `RETRY_AFTER` (1 h) ago.
2. GET `routes.txt`, wait `random.uniform(0.5, 2.0)` s, then GET `stops.txt`. Each request uses a
   desktop Firefox User-Agent, gzip, a 30 s timeout, and a dedicated `requests.Session` (the shared
   session sends an `InkyPi/1.0` UA). `If-None-Match`/`If-Modified-Since` are sent only
   when the DB is ready and a raw copy of that file is cached.
3. If both return 304, update `last_check` and stop (no rebuild).
4. Otherwise rebuild the DB from the new file(s); an unchanged file is read from its raw copy
   in `cache/`. Only after a successful import are the raw copies, ETags and
   `data_version` stored.
5. On any error, record `last_error`/`last_attempt` in `state.json`. With a ready DB, log a
   warning and keep serving the old data. Without one, raise `RuntimeError` so InkyPi
   shows the error.

`status()` returns `{ready, last_check, last_import, last_error, valid_until, stale}`,
where `stale` means the last successful check is more than 3 days old. It feeds the
settings page and the screen footer.

Verified live (2026-12-02): the first run downloads and imports in 1.6 s on the Mac
(including the request gap), and a forced re-check gets `304` for both files and skips
the rebuild. Pi Zero timing is still to be measured (step 9).

Called from `generate_image()` before rendering, and from the API (`status`/`refresh`)
when the settings page finds the DB empty.

## 6. Settings form, implemented in `settings.html`, `tallinn_transport.py` and `i18n.py`

Top level:

- **Language** (`language`): English / Eesti. Switching it relabels the form at once;
  the label tables come from `i18n.py` as JSON.
- **Font Size** (`fontSize`): the Calendar plugin's keys (`x-small` … `x-large`, default
  `normal`), listed from `plugins.calendar.constants.FONT_SIZES`.
- **Transport data** status line ("checked <date>", last error) with a **Check for
  updates** button (`POST api/refresh`).

Route blocks: 1–3, with an **Add route** button (hidden at 3) and a ✕ remove button (hidden when
only one block is left). Each block is a cascade of drop-downs:

| Control | Field name | Options from |
|---------|------------|--------------|
| Transport | `transport[]` | static: Bus / Trolleybus / Tram (`bus`, `trol`, `tram`; night buses excluded, D12); new blocks start on Bus |
| Route | `route[]` | `GET api/routes?transport=…` → `<num>  <main direction name>` |
| Direction | `direction[]` | `GET api/directions?transport=…&route=…` → main direction names; a single direction is auto-selected |
| Departure stop | `fromStop[]` | `GET api/stops?transport=…&route=…&direction=…`, all stops but the last |
| Destination stop | `toStop[]` | the same list, from the stop after the departure stop onwards |

- Changing a control clears and reloads every control below it. Responses are cached in the page.
- **Selects are never disabled**: disabled fields are not submitted, which would misalign the
  `[]` arrays between blocks. Empty choices are submitted as `""`, and `generate_image` validates them.
- **Edit mode** (`loadPluginSettings`): the saved values are re-selected level by level. If a
  saved value is no longer offered (data changed), the block shows "Saved value is no longer in
  the timetable data, please choose again."
- Settings store `transport` + route `num` + direction key + stop IDs, all stable
  across imports.

API actions (`TallinnTransport.handle_api`, served by the core route from step 4):

| Action | Method | Returns / errors |
|--------|--------|------------------|
| `status` | GET | `TTPData.status()`: `{ready, last_check, last_import, last_error, valid_until, stale}`, no network |
| `refresh` | POST | `ensure_data(force=True)` then `status`. Rate-limited: with data present, at most one download per 60 s |
| `routes` | GET | `[{num, name}]`, naturally sorted |
| `directions` | GET | `[{key, name}]`, `a-b` first |
| `stops` | GET | `[{id, name}]` in travel order of the main variant |

Missing or unknown parameters give 400. Data queries made before the first download give 503.

**First run:** the page calls `status`; if no data exists it shows "Downloading Tallinn
transport data…", calls `refresh` (about 2 s on the Mac), and then builds the form. On failure it
shows the error and a **Retry** button.

**Verified in headless Chrome** (`tools/settings_ui/`, 2026-12-02, live data):
- the full cascade, clearing on route change, the tram and night-bus lists, add up to 3 and remove;
- the Estonian relabel, and aligned form arrays;
- edit-mode prefill of 2 valid routes plus the warning for a stale third;
- the first-run download from an empty cache.

No JS errors were logged.

Server-side validation in `generate_image` (step 8): 1–3 complete route configs are required,
and the departure stop must come before the destination stop in at least one variant.
Otherwise raise a clear `RuntimeError`.

## 7. Schedule logic, implemented in `ttp_schedule.py` (pure, unit-tested)

`build_rows(variants, special_dates, now, count) -> [Row]`, where the variants come from
`TTPStore.variants_for_pair(transport, num, from_stop, to_stop)`.

1. **Candidate variants:** every variant of the route where `from_stop` comes before `to_stop`.
   This is the D3 merge; the reverse direction uses other platform IDs, so it never matches.
   Variants whose boarding flags forbid boarding at *from* or alighting at *to* are skipped.
2. **Departures:** service days from yesterday (for night trips after midnight) onwards. Each
   trip that runs that day (§2.4) and serves both stops becomes a `Departure(dep, arr)` of
   aware datetimes: the service day's local midnight plus the minutes, then localized
   (pytz or zoneinfo), so times stay wall-clock on DST change days. Duplicates across
   variants collapse. Further days are added only until `count` upcoming departures exist,
   up to 7 days ahead.
3. **Rows** (`Row.kind`):
   - `trip`: the latest departure before `now` (truncated to the minute) comes first with
     `past=True` (D5), followed by the upcoming departures (a departure at `now` counts as
     upcoming).
   - `separator`: inserted whenever the calendar date of the next departure changes (D6).
     A column never ends on a separator.
   - `message`: added when the next departure is more than 24 h away (`until` = its time)
     or there are none within 7 days (`until=None`). It's followed by the next departures,
     without a separator (D11).
4. The renderer asks for exactly as many rows as fit (`rows_for(panel, count)`). For the
   single-route layout it asks for `3 × per_column` rows and splits them with `split_columns`.

**Verified against independent data:** for route 1 at 20:45 on Wed 2026-12-02,
`build_rows` gives 21:01→21:27, 21:20→21:46, 21:40→22:06. The departures match TTP's SIRI
feed at Vana-Pääsküla, and the arrivals match the SIRI times at Kosmos (spike S1 capture).
The only `a-b1` short turn of route 1 (23:38 → Viru) appears through the merge.
Night bus 91 shows "until Saturday 00:30" on a Wednesday and skips Sat 26.12 (holiday, `1,0`).

## 8. Screen layout (`ttp_render.py`, Pillow via `PluginCanvas`)

Target: 800×480 landscape, black/white `epd7in5_V2`. The base unit is
`BASE_FONT * font_scale` (calendar-style scale). Honors the common style settings
(margins, frame, background/text color) through `PluginCanvas`.

```
┌────────────────────────┬────────────────────────┬────────────────────────┐
│ [bus]┏━━┓ Vana-Pääsküla │[tram]┏━━┓ Kopli -      │[trol]┏━━┓ Mustamäe -   │  header row 1:
│      ┃ 1┃ - Viru - Viimsi│      ┃T1┃ Kadriorg     │      ┃72┃ Kopli        │  icon, number box,
│      ┗━━┛               │      ┗━━┛              │      ┗━━┛              │  name wrapped to 2 lines
│ Hobujaama → Viru        │ Kopli → Balti jaam     │ Tondi → Vabaduse väljak│  header row 2
├────────────────────────┼────────────────────────┼────────────────────────┤
│ -08:02  →  08:06-       │ -08:00  →  08:09-      │ ...                    │  past departure, struck through
│ 08:14  →  08:18         │ 08:10  →  08:19        │                        │
│ 08:26  →  08:30         │ ...                    │                        │
│ ── Tomorrow ──          │                        │                        │  separator (D6)
│ 05:25  →  05:29         │                        │                        │
└────────────────────────┴────────────────────────┴────────────────────────┘
 Updated 08:07                                         (data stale warning)   footer (D8)
```

- **Header row 1:** transport icon (height = number box), route number in a
  **black rounded square with white bold text** (sized to fit `T1`/`24A`), and the
  direction name **wrapped to 2 lines** within the square's height (shrink font,
  then ellipsis). Header row 2: `<Departure stop> → <Destination stop>`, truncated
  with an ellipsis if needed.
- **Time rows:** three aligned sub-columns, `HH:MM`, `→` (centered), `HH:MM`, in a
  monospaced-digit layout (fixed advance width per digit, computed from the font).
- **2 or 3 routes:** equal-width columns with equal gutters and a thin vertical rule.
- **1 route (D7):** one full-width header, then 3 equal columns continuing the list.
  The past departure appears only once, at the top of column 1.
- **Footer (D8):** one small line, `Updated HH:MM` (localized) on the left and a warning on
  the right if `last_check` is more than 3 days old or today is past the data's
  `valid_to`.
- **Portrait (D9):** same algorithm in the narrower box. Fonts shrink via `fit_font`.
  It must not crash, but is not optimized.

Timezone is the device's configured timezone (expected `Europe/Tallinn`). Time
format is always 24 h (TTP convention).

### As built (step 7)

- **Pictograms** (`ttp_icons.py`) are drawn in code: front views of bus, trolleybus
  (poles), tram (pantograph) and night bus (crescent moon). They are drawn 4× oversized
  and downscaled, then used as a mask in the text color. The same code generated `icon.png`.
- **Jost has no `→` glyph**, so all arrows are drawn as a line plus a triangle. Jost's
  digits are proportional, so `HH:MM` is drawn with every digit centered in a
  fixed-width cell (tabular figures).
- The departure time is bold and the arrival time regular. The past row is drawn in
  regular weight and struck through.
- **Font scale:** the time font is `24 px × min(w, h)/480 × scale`. If the time row doesn't fit
  the column width (3 columns at large scales), the time font shrinks until it does. After
  the row count is known, rows stretch by up to 30 % to fill the column height.
- **Headers:** the direction name gets the largest font (≤ 0.85 × time font) at which it
  wraps to 2 lines beside the number box. In the stop line, a name that fits in half the
  width stays whole and the other name is truncated with an ellipsis.
- **Error panels** (`Panel.error`) show a centered, wrapped message in place of the rows.
  No schedule is computed for them.
- **Portrait** reuses the same layout and turned out readable (2 columns × 18 rows at
  480×800), more than the "must not crash" required by D9.
- **Speed:** a full 3-route render including schedules takes 44 ms cold on the Mac
  (≈1–1.5 s expected on the Pi Zero; step 9 will measure it).
- `tools/preview.py` renders the sample screens used for review.

### Refresh interval note

The screen is a snapshot. With a refresh interval of *R* minutes the first
"upcoming" row can be up to *R* minutes stale. The extra past row (D5) helps the
viewer orient. Recommend a 5–15 min interval for this plugin in the docs.

## 9. Implementation steps

1. **Done** (2026-12-03). **Spike S1, data semantics:** the weekday part was checked against the live
   SIRI feed on 2026-12-02 (§12). Weekends, holidays and the 7.12 timetable change were checked against
   the official GTFS feed on 2026-12-03 (§12.1). The one disagreement, which nights the night buses
   run, was resolved by excluding night buses altogether (D12). `tools/verify_siri.py`
   (both directions) and `tools/verify_gtfs.py` remain available for re-checks.
2. **Done** (2026-12-02). `ttp_parse.py`: stops + routes parsing (inheritance, SpecialDates block,
   nightbus mapping, main-direction assignment). Unit tests on trimmed fixtures
   (`tests/fixtures/ttp/`, made with `tools/make_fixtures.py`).
3. **Done** (2026-12-02). `ttp_db.py`: schema, atomic import, queries. `ttp_fetch.py`: conditional GET,
   pacing, backoff. Test with a mocked session (200/304/error paths).
4. **Done** (2026-12-02). Core: `BasePlugin.handle_api` hook + `GET/POST /plugin/<id>/api/<action>`
   route (`NotImplementedError` → 404, `ValueError` → 400, `RuntimeError` → 503, other → 500),
   documented in `docs/building_plugins.md`, tested in `tests/test_plugin_api.py`.
5. **Done** (2026-12-02). `settings.html`: cascading drop-downs, add/remove sub-forms, edit-mode
   prefill, first-run download (§6). The plugin is registered (`plugin-info.json`) with a
   placeholder `generate_image`. `icon.png` is still missing (step 8).
6. **Done** (2026-12-02). `ttp_schedule.py`: day types, merging, window, rollover, after-midnight,
   no-service message. Tests use fixed `now` values, including after-midnight, last
   departure of the day, Sunday-only gaps, and a holiday.
7. **Done** (2026-12-02). `ttp_render.py` + `ttp_icons.py` + i18n. Render tests for 1/2/3 routes at 800×480 (and a
   portrait smoke test). Save sample PNGs for visual review.
8. **Done** (2026-12-02). `tallinn_transport.py` wiring, `plugin-info.json`, `icon.png`, `.gitignore`,
   docs (`docs/building_plugins.md` section on `handle_api`; refresh-interval hint on the
   settings page). Verified through the real app (`inkypi.py --dev`, "Update Now") (§13).
9. **Done** (2026-12-02). Run on the Pi Zero: a cold `generate_image` takes 1.5 s (target < 5 s), and the
   DB is 1.06 MB (§13).

## 10. Tests (`tests/test_tallinn_transport.py`, fixtures in `tests/fixtures/ttp/`)

- Decoder: known-answer test on a captured `routes.txt` excerpt (route 1 `a-b`:
  first weekday trip 05:25 → 05:26 at stop 2).
- Parser: field inheritance, `0` = empty, nightbus classification (91 → nightbus,
  9 → bus), aggregate stops skipped, direction grouping (`a-b1`→`a-b`, `dp-a`→`b-a`).
- Day type: weekday, Saturday, Sunday, and a holiday mapped to `7` via specialWeekdays.
- Window: past row + upcoming rows, rollover separator, ≥ 24:00 trips shown after midnight,
  no-service message, merge of short-turn variants without duplicates.
- Fetch: 304 path does not touch the DB, an error keeps the old DB, the empty DB raises.
- API: each action returns the expected JSON, and an unknown plugin/action gives 404.
- Render: produces an image of device size for 1/2/3 routes and both languages without errors.

## 11. Risks and open items

- **Unofficial data format.** The files are the website's internal data, not a
  public API, and the format may change. Mitigation: strict parsing with clear errors,
  keeping the last good DB, and the footer warning on stale data.
- **Night buses:** excluded (D12), so the Fri+Sat vs Sat+Sun nights ambiguity (§12.1) no
  longer affects the plugin. If they are ever added back, settle that question first.
- **Stop ID mismatch across variants.** A short-turn variant might use a different
  platform ID at the same stop name. Not seen in S1 (route 1's variants share
  IDs). Revisit if the merge misses trips.
- **Terms of use.** Keep request volume minimal (2 requests/day at most, cached by
  Cloudflare) and identify as a normal browser, as the README asks.

## 12. Spike S1 findings (2026-12-02)

**Method.** The Chrome extension was not connected, and running the site's downloaded
JS locally was ruled out (it is untrusted code). Instead, `ttp_parse.py` was
ported from `JS/ti.js` and `JS/dijkstra.js` by reading them, then checked against
TTP's own real-time feed `siri-stop-departures.php?stopid=<SiriID>`. Each row of that
feed carries the trip's **scheduled** time (`ScheduleTimeInSeconds`, seconds after
midnight). The dev tool `tools/verify_siri.py` repeats the check (2 data files plus one request
per stop, 1 s apart).

**Result (Wednesday 2026-12-02, ~20:45–21:45): 75 of 80 SIRI departures matched our
decoded timetable to the minute.** That covers 6 stops, terminals and mid-route stops,
for bus (1, 5, 10, 18, 20, 27, 35, 36, 73), tram (T1, T2, T5, T6) and trolley (72, 83, 84).

- All 5 misses are tram **pull-in trips to Pärnu mnt depoo** (T1/T6 from Kopli
  and Volta). routes.txt has no such variant (it has only `dp-*` pull-out
  and some `b-dp` variants), so these trips are absent from the published data. This
  is a data-source limitation; the plugin will not show them.
- SIRI scheduled times have seconds (e.g. 21:01:42). routes.txt has whole
  minutes, which equal the SIRI time truncated (floor) to the minute.

**Data facts (live data, 2026-11-24 export):**

| Item | Value |
|------|-------|
| Stops (excluding `a…` aggregates) | 3680. Every route stop exists in stops.txt. |
| Route variants | 196: bus 149, tram 25, nightbus 12 (routes 91–96), trol 10 |
| Variant tags | `a-b` 80, `b-a` 80, `b1-a` 7, `a1-b` 5, `dp-a` 5, `dp-b` 5, `a-b1` 3, `b-dp` 3, `b-a2` 2, `a-c` 2, `b-a1`, `a2-b`, `b-c`, `c-a` |
| Trip weekday codes | only `12345`, `6`, `7` (no `0n` codes in Tallinn today) |
| `e`/`x` boarding prefixes, `#` comment rows, `TripIds` column | none present (parser supports them anyway) |
| Decoded rows | one padding row beyond the stop count. `explode_times(..., stop_count)` trims it. |
| Negative times | 8, all T5 `a-b` trips that end one stop early (`-1`) |
| Max time | 24:59 (night buses past midnight) |

**Decisions taken in the spike:**

1. **The weekday-override rows (SpecialDates rows without a set number) are ignored.**
   ti.js would read them as "these dates run on weekday X". In the current data
   both rows mark **512 Fri/Sat/Sun dates (and 176 others) as weekday `1`**.
   Applying them would show Monday timetables on every weekend through 2030, so they
   are clearly continuation rows of the preceding date sets, not overrides. The
   parser still collects them in `RoutesData.special_weekdays`, but `service_weekday()`
   does not apply them. A Saturday SIRI check will confirm this (step 1).
2. Holidays are the site's fixed Estonian list plus data set `1`. Good Friday is not in
   either source (the site only hard-coded 2023's), so it is treated as a normal Friday,
   matching the website.
3. The route-level `SpecialDates` weekday digit is applied as intended (see §2.4.2). It gives the same
   result as the site's planner for all current data (`1,7` and `1,0`).

**Code produced:** `ttp_parse.py`, with `parse_stops`, `parse_routes`, `explode_times`,
`holiday_days`, `service_weekday`, `variant_weekday`, `trip_runs`, `serves`. It is pure and has
no I/O. `tools/verify_siri.py` is a dev-only verification script.

### 12.1 Cross-check against the official GTFS feed (2026-12-03)

The live SIRI feed only covers about the next hour. To check weekends and holidays without waiting,
Tallinn's GTFS feed from the national public transport register was downloaded with the
user's OK: `https://eu-gtfs.remix.com/tallinn.zip`, 5.5 MB, GTFS dated 27.11.2026. It was
compared with our decode of TTP's `routes.txt` (export of 24.11.2026) using
`tools/verify_gtfs.py`. The comparison covers every city route and every stop: per date, the set
of departure clock times at each stop, matched by route number and `stop_code` (which equals
TTP's stop ID), with a trip's last stop excluded.

| Date | Identical stop departures | Remaining differences |
|------|---------------------------|-----------------------|
| Wed 2.12 | **194,992 / 194,992 (100 %)** | none |
| Fri 4.12 | **194,992 / 194,992 (100 %)** | none |
| Sat 5.12 | 136,004 / 137,678 (98.8 %) | night buses (see below); routes 33 and 18: 19 departures |
| Sun 6.12 | 132,881 / 132,975 (99.93 %) | one route 24A trip shifted by 1 min; night buses 1,650/1,655 match |
| Mon 7.12 (timetable change) | 194,499 / 196,606 (98.9 %) | night buses; routes 8, 26, 41: GTFS already has the new 7.12 timetable, TTP's export doesn't yet |
| Thu 24.12 (holiday) | 130,396 / 131,920 (98.8 %) | routes 38, 6, T4: GTFS weekend calendars end 20.12 (no data); 8, 26, 41: 7.12 timetable as above |
| Sat 26.12 (holiday) | 130,038 / 133,208 (97.6 %) | same as 24.12, plus night buses |

**Conclusions:**
- The decoder, the weekday/Saturday/Sunday selection, the holiday → Sunday rule (24.12, 25.12,
  26.12 and 1.1 are Sunday services in GTFS too) and trip-validity dating are confirmed. Every
  remaining non-night-bus difference traces to GTFS coverage (calendars ending 20.12) or a newer
  GTFS timetable than TTP's current export. The plugin's daily check will pick up TTP's update.
- **Night buses are the one real semantic difference.** Both sources hold the same trips:
  Saturday and Sunday services with first departures at 24:22/24:30. GTFS reads them literally
  (Saturday 24:30 = Sunday 00:30, so Sat→Sun and Sun→Mon nights). The TTP website's
  `ti.explodeTimes` subtracts 24 h from a first trip ≥ 24:00 ("fix Tallinn problem with nightbus"),
  giving Saturday 00:30, i.e. Fri→Sat and Sat→Sun nights. Our port follows the website.
  Public sources don't settle it: the 2023 pilot ran "Friday to Sunday"
  ([ERR 26.04.2023](https://www.err.ee/1608959350/tallinnas-alustavad-mai-keskpaigas-tood-oobussid),
  [ERR 19.05.2023](https://www.err.ee/1608983345/tallinnas-alustasid-oobussid-soitmist)).
  [TLT 05.01.2024](https://tlt.ee/en/new-night-bus-routes-to-be-introduced-in-tallinn/) only
  says "weekends". The [Transit app](https://transitapp.com/en/region/tallinn/tlt/bus-91) shows
  the next 91 on Sun 6.12 00:30, but it is GTFS-based. **Resolved by D12:** the user decided
  to exclude night buses altogether. The database is now schema version 2 without them, and
  older databases are re-imported automatically (74 routes instead of 80).
- `tools/verify_siri.py` now also reports the reverse direction: our departures inside the
  SIRI time window that SIRI does not list (`EXPECTED-NOT-IN-SIRI`). A night bus missing on the
  wrong night is therefore visible, not silently absent. On Thu 3.12 08:36 both directions matched:
  38/38 and 32/32.

## 13. Steps 8–9 findings (2026-12-02)

**Wiring (`TallinnTransport.generate_image`):**
1. `route_configs(settings)` reads the `[]` arrays of the 1–3 route blocks. Blocks with only
   the default transport left are dropped. If none remain → `RuntimeError("Choose at least one route…")`.
2. `ensure_data()` runs the daily check and raises only if no data exists at all.
3. Each block becomes a `Panel`. A partially filled block shows "Choose a route in the settings".
   An unknown route, unknown stop or a pair no variant serves in that order shows "Route or stop
   not found…" (localized). If every block of a multi-route config fails, it raises instead,
   so the error is visible in the web UI.
4. Only the special-date sets the configured variants need are loaded
   (`required_special_dates`), then the panels are rendered with the font scale, language,
   orientation and footer warning (`footer_warning`: expired data, else last check > 3 days ago).
5. **Time zone:** always `Europe/Tallinn`, not the device setting (other plugins default
   to `America/New_York`), because TTP times are Tallinn wall-clock times.

**Real app check:** `inkypi.py --dev` loaded the plugin through the registry. Then:
- `POST api/refresh` downloaded the data;
- "Update Now" with two routes in Estonian rendered through the refresh task into
  `mock_display_output/latest.png`, with correct times and the "Homme" separator.

`device_dev.json` was restored afterwards.

**Pi Zero WH** (Raspberry Pi OS Trixie 32-bit, Python 3.13.5, the service's own venv). The code
was copied to `/tmp` and the InkyPi service and checkout were left untouched. Each phase ran in
a fresh process:

| Measurement | First run | After optimization |
|-------------|-----------|--------------------|
| Plugin module import, beyond the shared `base_plugin`/PIL/requests (~4.5 s, loaded by every plugin) | 0.61 s | 0.16 s |
| First download + import (two requests, 0.5–2 s gap) | 7.8 s | n/a |
| Forced re-check, both files `304` | 1.6 s | n/a |
| Settings API `status`/`routes`/`directions`/`stops` | 10–30 ms each | n/a |
| Cold `generate_image`, 3 routes | 2.41 s | **1.50 s** |
| Warm `generate_image`, 3 routes / 1 route | 2.09 s / 1.04 s | **0.98 s / 0.45 s** |
| Peak RSS | 35 MB | 35 MB |
| DB size | 1.06 MB | 1.06 MB |

The optimizations came from profiling on the Pi:
- `special_dates()` loaded all ~6,000 rows (0.78 s), so it now loads only the needed sets.
- pytz localized every candidate departure (1.7 s). `build_rows` now works in naive Tallinn
  wall-clock time and localizes only the rows it returns.
- The module-level `pytz.timezone(...)` (0.45 s at import) became a function.

The Pi-rendered image matched the Mac render, and trolley 72's 21:30/21:42 departures from
Mustamäe match the S1 SIRI capture.

**Note for deployment:** DHCP moved the Pi from 192.168.7.109 to 192.168.7.112 during
this session, so the `ktsframe` SSH alias needs updating (or a DHCP reservation).
