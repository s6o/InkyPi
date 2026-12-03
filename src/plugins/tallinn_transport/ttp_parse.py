"""Parsers for the Tallinn public transport (TTP) data files.

transport.tallinn.ee runs on the stops.lt engine; its timetables come from two
';'-separated UTF-8 files that this module parses:

  data/stops.txt   stop id, SIRI id, coordinates, name
  data/routes.txt  routes, route variants, stop sequences and encoded timetables

The parsing rules are a port of the site's own loaders in JS/ti.js
(ti.loadStops, ti.loadRoutes, ti.explodeTimes) and the day-type rules of
JS/dijkstra.js; see PLAN.md section 2 for the format description.

Pure functions only: no I/O, no database, so everything here is unit-testable.
"""

from dataclasses import dataclass, field
from datetime import date, timedelta

EPOCH = date(1970, 1, 1)
MINUTES_PER_DAY = 1440

# Transport types the plugin offers. Night buses (bus routes 90-99, classified as
# "nightbus" by classify_transport) are excluded by user decision (PLAN.md D12).
TRANSPORT_TYPES = ("bus", "trol", "tram")
EXCLUDED_TRANSPORTS = ("nightbus",)

# Estonian national holidays the site applies to every route as "Sunday" (weekday 7),
# hard-coded in JS/dijkstra.js for cfg.defaultLanguage == 'ee' as (month, day).
FIXED_HOLIDAYS = ((1, 1), (2, 24), (5, 1), (6, 23), (6, 24), (8, 20), (12, 24), (12, 25), (12, 26))

# Special date set that holds the national holidays in routes.txt.
HOLIDAY_SET_ID = "1"


def day_number(d):
    """Days since 1970-01-01, the date unit used throughout the TTP data."""
    return (d - EPOCH).days


def from_day_number(n):
    return EPOCH + timedelta(days=n)


@dataclass
class Stop:
    id: str
    siri_id: str
    name: str
    lat: float
    lng: float


@dataclass
class Variant:
    """One route variant row of routes.txt (a direction or a short-turn of a route)."""
    num: str                 # route number: '1', '24A', 'T1'
    transport: str           # 'bus' | 'trol' | 'tram' | 'nightbus' (nightbus: not imported)
    tag: str                 # variant tag: 'a-b', 'b-a', 'a-b1', 'dp-a', ...
    name: str                # direction name: 'Vana-Pääsküla - Viru - Viimsi'
    weekdays: str            # route-level weekdays, e.g. '1234567z' (informational)
    special_dates: list      # [(set_id, weekday)] overrides, weekday '0' = no service
    stops: list              # stop ids, aligned with the rows of the decoded timetable
    boarding: str            # per stop: '0' normal, '1' boarding only, '2' alighting only; '' = all normal
    times: str               # encoded timetable line (decode with explode_times)
    direction: str = ""      # tag of the main variant this one belongs to (assign_directions)
    is_main: bool = False


@dataclass
class Timetable:
    """Decoded timetable of one variant: times[stop_index][trip_index] in minutes after
    midnight of the service day (may exceed 1440 for trips running past midnight)."""
    times: list
    weekdays: list           # per trip, e.g. '12345', '6', '7'
    valid_from: list         # per trip, day number, 0 = unbounded
    valid_to: list           # per trip, day number, 0 = unbounded

    @property
    def trip_count(self):
        return len(self.weekdays)


@dataclass
class RoutesData:
    variants: list = field(default_factory=list)
    special_dates: dict = field(default_factory=dict)     # set_id -> set(day numbers)
    special_weekdays: dict = field(default_factory=dict)  # day number -> weekday (1..7)


# --------------------------------------------------------------------- helpers
def _lines(text):
    if text.startswith("﻿"):
        text = text[1:]
    return text.replace("\r\n", "\n").replace("\r", "\n").split("\n")


def _header(line):
    return {name.strip().upper(): i for i, name in enumerate(line.split(";"))}


def _get(parts, fld, name):
    i = fld.get(name)
    if i is None or i >= len(parts):
        return ""
    return parts[i]


def _inherit(value, current):
    """routes.txt/stops.txt convention: empty = same as previous row, '0' = empty."""
    if value:
        return "" if value == "0" else value
    return current


def classify_transport(num, transport):
    """ti.transportRoutes for 'tallinna-linn': bus routes 90-99 are night buses."""
    head = num.split("(", 1)[0].strip()
    digits = ""
    for ch in head:  # parseInt semantics: leading digits only
        if not ch.isdigit():
            break
        digits += ch
    if digits and 90 <= int(digits) <= 99:
        return "nightbus"
    return transport


def _decode_days(encoded):
    """Delta-encoded day list of a SpecialDates row; an empty delta repeats the previous one."""
    days, day, delta = [], 0, 0
    for value in encoded.split(","):
        if value:
            delta = int(value)
        day += delta
        days.append(day)
    return days


# --------------------------------------------------------------------- stops
def parse_stops(text):
    """Parse stops.txt into {stop_id: Stop}. Aggregate 'station' rows (ids starting
    with 'a') are skipped; an empty name inherits the previous row's name."""
    lines = _lines(text)
    if not lines or not lines[0]:
        raise ValueError("stops.txt is empty")
    fld = _header(lines[0])
    fld["ID"] = 0
    for required in ("LAT", "LNG", "NAME"):
        if required not in fld:
            raise ValueError(f"stops.txt header lacks column {required}")

    stops = {}
    name = ""
    for line in lines[1:]:
        if len(line) <= 1:
            continue
        parts = line.split(";")
        name = _inherit(_get(parts, fld, "NAME"), name)
        stop_id = parts[0].strip()
        if not stop_id or stop_id.startswith("a"):
            continue
        try:
            lat = int(_get(parts, fld, "LAT")) / 100000
            lng = int(_get(parts, fld, "LNG")) / 100000
        except ValueError:
            lat = lng = 0.0
        stops[stop_id] = Stop(stop_id, _get(parts, fld, "SIRIID"), name, lat, lng)
    return stops


# --------------------------------------------------------------------- routes
def parse_routes(text):
    """Parse routes.txt into RoutesData (variants + special dates).

    Every variant row is followed by its encoded timetable line, which is kept
    encoded (see explode_times)."""
    lines = _lines(text)
    if not lines or not lines[0]:
        raise ValueError("routes.txt is empty")
    fld = _header(lines[0])
    fld["ROUTENUM"] = 0
    for required in ("AUTHORITY", "TRANSPORT", "ROUTETYPE", "ROUTENAME", "ROUTESTOPS"):
        if required not in fld:
            raise ValueError(f"routes.txt header lacks column {required}")

    data = RoutesData()
    num = authority = transport = name = weekdays = special = ""
    i, count = 1, len(lines)
    while i < count:
        line = lines[i]
        i += 1
        if len(line) <= 1 or line.startswith("#"):  # '#' rows are route comments
            continue
        parts = line.split(";")
        authority = _inherit(_get(parts, fld, "AUTHORITY"), authority)

        if authority == "SpecialDates":
            days = _decode_days(_get(parts, fld, "VALIDITYPERIODS"))
            if parts[0]:
                data.special_dates.setdefault(parts[0], set()).update(days)
            else:
                # Rows without a set number override the weekday of their dates (ti.js).
                # In the current Tallinn data these rows look like continuations of the
                # preceding set (weekend dates marked weekday '1'); see PLAN.md S1 findings.
                try:
                    weekday = int(_get(parts, fld, "WEEKDAYS") or 0)
                except ValueError:
                    weekday = 0
                if 1 <= weekday <= 7:
                    for d in days:
                        data.special_weekdays[d] = weekday
            continue

        if parts[0]:
            num = "" if parts[0] == "-" else parts[0]
        name = _get(parts, fld, "ROUTENAME") or name
        transport = _inherit(_get(parts, fld, "TRANSPORT"), transport)
        special = _inherit(_get(parts, fld, "SPECIALDATES"), special)
        weekdays = _inherit(_get(parts, fld, "WEEKDAYS"), weekdays)

        times = lines[i] if i < count else ""
        i += 1  # the timetable line belongs to this variant

        if "разв" in num:  # Cyrillic 'razv': route not in use
            continue

        stop_ids, flags = [], []
        for stop_id in _get(parts, fld, "ROUTESTOPS").split(","):
            stop_id = stop_id.strip()
            if not stop_id:
                continue
            flag = "0"
            if stop_id[0] == "e":
                flag, stop_id = "1", stop_id[1:]
            elif stop_id[0] == "x":
                flag, stop_id = "2", stop_id[1:]
            stop_ids.append(stop_id)
            flags.append(flag)

        values = [v for v in special.split(",")] if special else []
        overrides = list(zip(values[0::2], values[1::2]))

        data.variants.append(Variant(
            num=num,
            transport=classify_transport(num, transport),
            tag=_get(parts, fld, "ROUTETYPE"),
            name=name,
            weekdays=weekdays,
            special_dates=overrides,
            stops=stop_ids,
            boarding="".join(flags) if any(f != "0" for f in flags) else "",
            times=times,
        ))
    return data


# --------------------------------------------------------------------- directions
MAIN_TAGS = ("a-b", "b-a")


def ordered_overlap(a, b):
    """Length of the longest common subsequence of two stop id lists."""
    prev = [0] * (len(b) + 1)
    for x in a:
        cur = [0]
        for j, y in enumerate(b):
            cur.append(prev[j] + 1 if x == y else max(prev[j + 1], cur[j]))
        prev = cur
    return prev[-1]


def assign_directions(variants):
    """Group each route's variants into main directions (sets direction/is_main).

    The 'a-b' and 'b-a' variants are the main directions. Every other variant
    (short turns 'a-b1', depot runs 'dp-a', branches 'a-c', ...) joins the main
    direction sharing the longest ordered run of stop ids with it; opposite
    directions use different platform ids and share at most a terminal, so a
    variant overlapping no main direction by 2+ stops becomes a main direction
    itself (also covers routes without 'a-b'/'b-a' tags)."""
    groups = {}
    for v in variants:
        groups.setdefault((v.transport, v.num), []).append(v)

    for route_variants in groups.values():
        order = sorted(route_variants, key=lambda v: (v.tag not in MAIN_TAGS,
                                                      MAIN_TAGS.index(v.tag) if v.tag in MAIN_TAGS else 0,
                                                      -len(v.stops)))
        mains = []
        for v in order:
            if v.tag in MAIN_TAGS and not any(m.tag == v.tag for m in mains):
                v.is_main, v.direction = True, v.tag
                mains.append(v)
                continue
            best, score = None, 0
            for m in mains:
                s = ordered_overlap(v.stops, m.stops)
                # tie-break: the main direction ending at the same stop
                if s > score or (s == score and best is not None and s > 0
                                 and m.stops[-1] == v.stops[-1] and best.stops[-1] != v.stops[-1]):
                    best, score = m, s
            if best is not None and score >= 2:
                v.is_main, v.direction = False, best.direction
            else:
                v.is_main, v.direction = True, v.tag
                mains.append(v)
    return variants


# --------------------------------------------------------------------- timetables
def explode_times(encoded, stop_count=None, has_trip_ids=False):
    """Decode a timetable line (port of ti.explodeTimes).

    Layout: trip start times (cumulative deltas) up to an empty field, then
    run-length encoded valid_from, valid_to and weekdays per trip, optional trip id
    sections, then per following stop the travel time from the previous stop as
    run-length encoded (delta, count) pairs where dt starts at 5 for each stop row.

    stop_count trims the trailing padding row the encoder emits."""
    t = encoded.strip().split(",")
    n = len(t)

    starts = []
    i = 0
    prev = 0
    while i < n and t[i] != "":
        prev += int(t[i])
        if i == 0 and prev >= MINUTES_PER_DAY:  # Tallinn night buses: first trip >= 24:00
            prev -= MINUTES_PER_DAY
        starts.append(prev)
        i += 1
    w = len(starts)

    def runs(i, numeric):
        """Read (value, count) pairs after index i; an empty count fills the rest."""
        values = []
        while i + 1 < n:
            i += 1
            raw = t[i]
            value = (int(raw) if raw else 0) if numeric else raw
            i += 1
            k = t[i] if i < n else ""
            if k == "":
                values.extend([value] * (w - len(values)))
                return i, values
            values.extend([value] * int(k))
        values.extend([0 if numeric else ""] * (w - len(values)))
        return i, values

    i, valid_from = runs(i, True)
    i, valid_to = runs(i, True)
    i, weekdays = runs(i, False)

    if has_trip_ids:  # trip ids, then trip codes, each terminated by an empty field
        for _ in range(2):
            i += 1
            while i < n and t[i] != "":
                i += 1

    flat = list(starts)
    j = w
    left = w
    dt = 5
    while i + 1 < n:
        i += 1
        dt += (int(t[i]) if t[i] else 0) - 5
        i += 1
        k = t[i] if i < n else ""
        if k != "":
            k = int(k)
            if k <= left:
                left -= k
            else:
                k, left = left, 0
        else:
            k, left = left, 0
        for _ in range(k):
            flat.append(dt + flat[j - w])
            j += 1
        if left <= 0:
            left = w
            dt = 5

    rows = [flat[r * w:(r + 1) * w] for r in range(len(flat) // w)] if w else []
    if stop_count is not None:
        rows = rows[:stop_count]
    return Timetable(rows, weekdays[:w], valid_from[:w], valid_to[:w])


# --------------------------------------------------------------------- day types
def holiday_days(special_dates, years):
    """Day numbers treated as Sunday for every route: the site's fixed Estonian
    holidays for the given years plus the data's holiday set.

    special_dates: {set_id: set(day numbers)} (RoutesData.special_dates or
    TTPStore.special_dates())."""
    days = {day_number(date(y, m, d)) for y in years for m, d in FIXED_HOLIDAYS}
    days |= set(special_dates.get(HOLIDAY_SET_ID, ()))
    return days


def service_weekday(day, holidays):
    """Weekday (1=Mon..7=Sun) whose timetable applies on the given day number.

    The data's weekday-override rows (RoutesData.special_weekdays) are deliberately
    not applied; see PLAN.md S1 findings."""
    if day in holidays:
        return 7
    return from_day_number(day).isoweekday()


def variant_weekday(variant, day, weekday, special_dates):
    """Apply a variant's route-level SpecialDates overrides (dijkstra.js): returns the
    weekday to use, or None when the variant does not run on that day."""
    for set_id, override in variant.special_dates:
        if day in special_dates.get(set_id, ()):
            if override == "0":
                return None
            if override not in ("*", ""):
                return int(override)
            return weekday
    return weekday


def trip_runs(timetable, trip, day, weekday):
    """True if trip runs on service day `day` with timetable weekday `weekday`
    (dijkstra.js trip filter). valid_from > 40000 marks private trips, which the
    day comparison excludes naturally."""
    days = timetable.weekdays[trip]
    vf, vt = timetable.valid_from[trip], timetable.valid_to[trip]
    if day < vf or (vt and day > vt):
        return False
    if days.startswith("0"):  # '0n': runs every n-th day counted from valid_from
        n = int(days) if days.isdigit() else 0
        return n > 0 and (day - vf) % n == 0
    return str(weekday) in days


def serves(timetable, stop_index, trip):
    """A negative time means the trip does not serve that stop."""
    return timetable.times[stop_index][trip] >= 0
