"""Dev tool (spike S1): check ttp_parse against live TTP data and the SIRI feed.

Parses routes.txt/stops.txt, prints data statistics and anomalies, then compares
today's decoded departures at the given stops with the scheduled times TTP's
real-time feed (siri-stop-departures.php) reports. Requests are spaced 1 s apart.

usage (from the repo root):
  python3 src/plugins/tallinn_transport/tools/verify_siri.py src <data dir> 04401-1,09005-1,...

<data dir> must contain routes.txt and stops.txt downloaded from
https://transport.tallinn.ee/data/. Not used by the plugin at runtime.
"""
import collections, sys, time, urllib.request
from datetime import datetime, date, timedelta

sys.path.insert(0, sys.argv[1])
from plugins.tallinn_transport import ttp_parse as P  # noqa: E402

data_dir = sys.argv[2]
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:133.0) Gecko/20100101 Firefox/133.0"

stops = P.parse_stops(open(f"{data_dir}/stops.txt", encoding="utf-8").read())
rd = P.parse_routes(open(f"{data_dir}/routes.txt", encoding="utf-8").read())

print(f"stops: {len(stops)}  variants: {len(rd.variants)}  special sets: {len(rd.special_dates)}"
      f"  weekday overrides: {len(rd.special_weekdays)}")
print("transport:", collections.Counter(v.transport for v in rd.variants))
print("night bus routes (excluded from the plugin, PLAN D12):", sorted({v.num for v in rd.variants if v.transport == 'nightbus'}))
print("tags:", collections.Counter(v.tag for v in rd.variants).most_common())
print("boarding flags present:", sum(1 for v in rd.variants if v.boarding))

missing = collections.Counter(s for v in rd.variants for s in v.stops if s not in stops)
print("route stops missing from stops.txt:", dict(missing) or "none")

wd_codes = collections.Counter()
neg = rows_short = 0
max_t = 0
for v in rd.variants:
    tt = P.explode_times(v.times, len(v.stops))
    if len(tt.times) < len(v.stops):
        rows_short += 1
        print("  SHORT", v.num, v.tag, len(tt.times), len(v.stops))
    wd_codes.update(tt.weekdays)
    for row in tt.times:
        neg += sum(1 for x in row if x < 0)
        max_t = max(max_t, max(row))
    v._tt = tt
print("trip weekday codes:", wd_codes.most_common())
print(f"variants with fewer rows than stops: {rows_short}  negative times: {neg}  max time: {max_t // 60}:{max_t % 60:02d}")

# Same stop name, different platform ids within one route direction (short-turn mismatch risk)
by_route = collections.defaultdict(list)
for v in rd.variants:
    by_route[(v.transport, v.num)].append(v)

today = date.today()
day = P.day_number(today)
holidays = P.holiday_days(rd.special_dates, {today.year, today.year + 1})
weekday = P.service_weekday(day, holidays)
print(f"\ntoday {today} weekday {weekday}")
for d in (date(2026, 12, 24), date(2026, 12, 25), date(2026, 12, 26), date(2027, 1, 1), date(2026, 12, 5)):
    print(f"  {d} {d.strftime('%a')} -> service weekday {P.service_weekday(P.day_number(d), holidays)}")


def scheduled(stop_id, d):
    """{(transport, num): set(minutes)} departures at stop_id at clock times on calendar day d:
    d's own trips before 24:00 plus the previous service day's trips after midnight."""
    out = collections.defaultdict(set)
    for service_day, shift in ((d - timedelta(days=1), -1440), (d, 0)):
        dayn = P.day_number(service_day)
        wd = P.service_weekday(dayn, holidays)
        for v in rd.variants:
            vwd = P.variant_weekday(v, dayn, wd, rd.special_dates)
            if vwd is None:
                continue
            tt = v._tt
            for idx, sid in enumerate(v.stops):
                if sid != stop_id or idx == len(v.stops) - 1:
                    continue
                for trip in range(tt.trip_count):
                    if P.trip_runs(tt, trip, dayn, vwd) and P.serves(tt, idx, trip):
                        minute = tt.times[idx][trip] + shift
                        if 0 <= minute < 1440:
                            out[(v.transport if v.transport != 'nightbus' else 'bus', v.num)].add(minute)
    return out


def siri(siri_id):
    url = f"https://transport.tallinn.ee/siri-stop-departures.php?stopid={siri_id}&time={int(time.time() * 1000)}"
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=20) as r:
        lines = r.read().decode("utf-8").splitlines()
    rows = []
    for line in lines[2:]:
        p = line.split(",")
        if len(p) >= 4 and p[3].isdigit():
            rows.append((p[0], p[1], int(p[3]), p[4]))
    return rows


checks = sys.argv[3].split(",") if len(sys.argv) > 3 else []
total = ok = expected_total = expected_missing = 0
for stop_id in checks:
    s = stops[stop_id]
    now = datetime.now()
    now_min = now.hour * 60 + now.minute
    ours = scheduled(stop_id, now.date())
    got = siri(s.siri_id)
    time.sleep(1.0)
    print(f"\n{stop_id} {s.name} (siri {s.siri_id}): {len(got)} SIRI departures")
    seen = collections.defaultdict(set)
    for transport, num, sched_s, dest in got:
        minute = (sched_s // 60) % 1440
        seen[(transport, num)].add(minute)
        cand = ours.get((transport, num), set())
        hit = minute in cand
        near = sorted(cand, key=lambda m: abs(m - minute))[:1]
        total += 1
        ok += hit
        mark = "OK " if hit else "MISS"
        print(f"  {mark} {transport:5} {num:4} {minute // 60:02d}:{minute % 60:02d} ({sched_s % 60:2d}s) -> {dest:20}"
              + ("" if hit else f" nearest ours: {[f'{m // 60:02d}:{m % 60:02d}' for m in near]}"))
    # Reverse check: departures we expect inside the window SIRI covers but SIRI does not list
    # (decisive when a route is not running at all, e.g. night buses on the wrong night).
    minutes = [(sched_s // 60) % 1440 for _, _, sched_s, _ in got]
    window_end = max(minutes) if minutes else now_min + 45
    for key, cand in sorted(ours.items()):
        for minute in sorted(cand):
            if now_min + 2 <= minute <= window_end - 2:  # SIRI drops departures right at the edges
                expected_total += 1
                if minute not in seen[key]:
                    expected_missing += 1
                    print(f"  EXPECTED-NOT-IN-SIRI {key[0]:5} {key[1]:4} {minute // 60:02d}:{minute % 60:02d}")
print(f"\nSIRI departures found in our decode: {ok}/{total}")
print(f"our departures in the SIRI window that SIRI lists: {expected_total - expected_missing}/{expected_total}")
