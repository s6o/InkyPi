"""Dev tool: render sample screens (1-3 routes, languages, scales, frame, portrait) to PNGs.

usage (from the repo root, in a venv with the dev requirements):
  python src/plugins/tallinn_transport/tools/preview.py src <ttp.sqlite> <out dir>

The database can be a live download (cache/ttp.sqlite) or one built from
tests/fixtures/ttp with ttp_db.build_db (lower MIN_STOPS/MIN_ROUTES first).
"""
import os, sys
from datetime import datetime
sys.path.insert(0, sys.argv[1])
import pytz
from plugins.tallinn_transport import ttp_db, ttp_schedule as S
from plugins.tallinn_transport.i18n import ScreenText
from plugins.tallinn_transport.ttp_render import Panel, render_timetables

store = ttp_db.TTPStore(sys.argv[2]); out = sys.argv[3]
sd = store.special_dates(); tz = pytz.timezone("Europe/Tallinn")

def cfg(transport, num, direction, i, k):
    stops = store.stops(transport, num, direction)
    a, b = stops[i], stops[k if k >= 0 else len(stops) + k]
    return (transport, num, direction, a, b)

CFGS = {
    "bus1": cfg("bus", "1", "a-b", 0, 12),
    "t1": cfg("tram", "T1", "b-a", 2, 8),
    "bus9": cfg("bus", "9", "a-b", 0, 6),
    "bus27": cfg("bus", "27", "a-b", 3, -1),
    "t5": cfg("tram", "T5", "a-b", 0, -1),
}

def render(name, keys, now, lang="en", scale=1.0, settings=None, warning=None, size=(800, 480)):
    now = tz.localize(now)
    panels, variants = [], []
    for key in keys:
        transport, num, direction, a, b = CFGS[key]
        panels.append(Panel(transport, num, store.route_name(transport, num, direction), a["name"], b["name"]))
        variants.append(store.variants_for_pair(transport, num, a["id"], b["id"]))
    rows_for = lambda i, n: S.build_rows(variants[i], sd, now, n)
    img = render_timetables(size, settings or {}, panels, rows_for, now, ScreenText(lang), scale, warning)
    img.save(os.path.join(out, name + ".png"))
    print(name, img.size)

render("one_route_evening", ["bus1"], datetime(2026, 12, 2, 20, 45))
render("two_routes_et", ["bus1", "t1"], datetime(2026, 12, 2, 8, 5), lang="et")
render("three_routes_late", ["bus1", "t1", "bus9"], datetime(2026, 12, 2, 23, 20), warning="Timetables not updated since 28.11.")
render("three_routes_large", ["bus27", "t5", "t1"], datetime(2026, 12, 5, 14, 0), scale=1.3)
render("three_routes_xsmall_frame", ["bus1", "t1", "bus27"], datetime(2026, 12, 3, 7, 0), scale=0.7,
       settings={"selectedFrame": "Rectangle"})
render("portrait", ["bus1", "t1"], datetime(2026, 12, 2, 8, 5), size=(480, 800))
