"""Dev tool (spike S1 follow-up): compare decoded TTP timetables with the official GTFS feed.

The Estonian public transport register publishes Tallinn's timetables as GTFS
(https://eu-gtfs.remix.com/tallinn.zip). Unlike the SIRI feed (next ~hour only),
GTFS has calendars for every date, so weekends, night buses and holidays can be
checked on any day.

For every given date, every city route and every stop, the set of departure times
(clock time on that calendar date) decoded by ttp_parse from routes.txt is compared
with the GTFS set (matched by route number and stop_code == TTP stop id). A trip's
last stop is excluded on both sides (it is an arrival, not a departure). Night trips
are compared as absolute times, so it does not matter which service day either
source files them under.

usage (from the repo root):
  python3 src/plugins/tallinn_transport/tools/verify_gtfs.py src <ttp dir> <gtfs dir> 2026-12-05 2026-12-24 ...

<ttp dir> holds routes.txt + stops.txt from https://transport.tallinn.ee/data/,
<gtfs dir> the unzipped GTFS feed. Reads CSV only. Not used by the plugin at runtime.
"""
import collections
import csv
import sys
from datetime import date, datetime, timedelta

sys.path.insert(0, sys.argv[1])
from plugins.tallinn_transport import ttp_parse as P  # noqa: E402

TTP_DIR, GTFS_DIR = sys.argv[2], sys.argv[3]
DATES = [date.fromisoformat(d) for d in sys.argv[4:]]
GTFS_TYPES = {"bus": "bus", "nightbus": "bus", "trol": "trol", "tram": "tram"}


def rows(name):
    with open(f"{GTFS_DIR}/{name}", encoding="utf-8-sig", newline="") as f:
        yield from csv.DictReader(f)


# ------------------------------------------------------------------ GTFS side
def gtfs_services():
    """{service_id: set(dates)} from calendar.txt + calendar_dates.txt."""
    out = collections.defaultdict(set)
    for r in rows("calendar.txt"):
        start = datetime.strptime(r["start_date"], "%Y%m%d").date()
        end = datetime.strptime(r["end_date"], "%Y%m%d").date()
        days = [r[k] == "1" for k in ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")]
        d = start
        while d <= end:
            if days[d.weekday()]:
                out[r["service_id"]].add(d)
            d += timedelta(days=1)
    for r in rows("calendar_dates.txt"):
        d = datetime.strptime(r["date"], "%Y%m%d").date()
        (out[r["service_id"]].add if r["exception_type"] == "1" else out[r["service_id"]].discard)(d)
    return out


def gtfs_departures(window):
    """{(type, num, stop_code, day): set(minutes)} for city routes on the given calendar days."""
    services = gtfs_services()
    route_key = {}
    for r in rows("routes.txt"):
        rid = r["route_id"]
        if rid.startswith("tallinna-lin_"):
            route_key[rid] = (rid.split("_")[1], r["route_short_name"])
    trip_info = {}
    for r in rows("trips.txt"):
        if r["route_id"] in route_key:
            trip_info[r["trip_id"]] = (route_key[r["route_id"]], services.get(r["service_id"], set()))
    stop_code = {r["stop_id"]: r["stop_code"] for r in rows("stops.txt")}

    by_trip = collections.defaultdict(list)
    for r in rows("stop_times.txt"):
        if r["trip_id"] in trip_info:
            by_trip[r["trip_id"]].append((int(r["stop_sequence"]), r["stop_id"], r["departure_time"]))

    out = collections.defaultdict(set)
    for trip_id, stops in by_trip.items():
        (transport, num), service_days = trip_info[trip_id]
        stops.sort()
        for service_day in service_days:
            for _, stop_id, t in stops[:-1]:  # last stop: arrival only
                h, m, _ = (int(x) for x in t.split(":"))
                when = datetime.combine(service_day, datetime.min.time()) + timedelta(minutes=h * 60 + m)
                if when.date() in window:
                    out[(transport, num, stop_code.get(stop_id, stop_id), when.date())].add(when.hour * 60 + when.minute)
    return out


# ------------------------------------------------------------------ TTP side
def ttp_departures(window):
    rd = P.parse_routes(open(f"{TTP_DIR}/routes.txt", encoding="utf-8").read())
    years = {d.year for d in window} | {min(window).year - 1}
    holidays = P.holiday_days(rd.special_dates, years)
    service_days = sorted({d + timedelta(days=o) for d in window for o in (-1, 0)})
    out = collections.defaultdict(set)
    for v in rd.variants:
        tt = P.explode_times(v.times, len(v.stops))
        for service_day in service_days:
            day = P.day_number(service_day)
            weekday = P.variant_weekday(v, day, P.service_weekday(day, holidays), rd.special_dates)
            if weekday is None:
                continue
            for trip in range(tt.trip_count):
                if not P.trip_runs(tt, trip, day, weekday):
                    continue
                served = [i for i in range(len(v.stops)) if P.serves(tt, i, trip)]
                for i in served[:-1]:  # last served stop: arrival only
                    when = datetime.combine(service_day, datetime.min.time()) + timedelta(minutes=tt.times[i][trip])
                    if when.date() in window:
                        out[(GTFS_TYPES[v.transport], v.num, v.stops[i], when.date())].add(when.hour * 60 + when.minute)
    return out


def hhmm(m):
    return f"{m // 60:02d}:{m % 60:02d}"


window = set(DATES)
gtfs = gtfs_departures(window)
ttp = ttp_departures(window)

for d in DATES:
    keys = {k for k in gtfs if k[3] == d} | {k for k in ttp if k[3] == d}
    both = only_ttp = only_gtfs = 0
    diffs = collections.Counter()
    examples = []
    for k in keys:
        a, b = ttp.get(k, set()), gtfs.get(k, set())
        both += len(a & b)
        only_ttp += len(a - b)
        only_gtfs += len(b - a)
        if a != b:
            diffs[(k[0], k[1])] += len(a ^ b)
            if len(examples) < 4:
                examples.append(f"{k[0]} {k[1]} @{k[2]}: TTP-only {[hhmm(m) for m in sorted(a - b)][:4]}"
                                f" GTFS-only {[hhmm(m) for m in sorted(b - a)][:4]}")
    total = both + only_ttp + only_gtfs
    print(f"{d} {d.strftime('%a')}: {both}/{total} stop departures identical "
          f"({100 * both / max(total, 1):.2f} %), TTP-only {only_ttp}, GTFS-only {only_gtfs}")
    if diffs:
        print("   routes with differences:", diffs.most_common(8))
        for e in examples:
            print("   e.g.", e)
    night = {k: v for k, v in gtfs.items() if k[3] == d and k[1] in {"91", "92", "93", "94", "95", "96"}}
    if night or any(k[3] == d and k[1] in {"91", "92", "93", "94", "95", "96"} for k in ttp):
        nb = sum(len(v) for v in night.values())
        nb_both = sum(len(v & ttp.get(k, set())) for k, v in night.items())
        print(f"   night buses 91-96: {nb_both}/{nb} GTFS departures matched")
