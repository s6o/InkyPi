"""Departure windows for a configured route (PLAN.md section 7).

Pure logic: takes the variants serving a departure -> destination stop pair
(ttp_db.TTPStore.variants_for_pair) and the special date sets, and returns the
rows one timetable column shows at a given moment:

  * the most recent past departure (struck through on screen, PLAN D5),
  * the upcoming departures, merged over all variants and de-duplicated (D3),
  * a day separator row whenever the calendar date of the departures changes (D6),
  * a message row when nothing departs within 24 h (D11), looking ahead MAX_DAYS.

Times in the data are wall-clock minutes after midnight of the service day and may
exceed 24:00 (night buses). All candidate departures are computed as naive Tallinn
wall-clock datetimes (midnight + minutes); only the rows returned are localized, since
localizing every candidate with pytz took over a second per render on a Pi Zero.
"""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from plugins.tallinn_transport import ttp_db, ttp_parse

TRIP = "trip"
SEPARATOR = "separator"
MESSAGE = "message"

MAX_DAYS = 7
NO_SERVICE_GAP = timedelta(hours=24)


@dataclass(frozen=True, order=True)
class Departure:
    dep: datetime
    arr: datetime


@dataclass
class Row:
    kind: str
    departure: Departure = None
    past: bool = False
    day: date = None        # SEPARATOR: calendar day of the departures that follow
    until: datetime = None  # MESSAGE: next departure, None when none within MAX_DAYS

    @classmethod
    def trip(cls, departure, past=False):
        return cls(TRIP, departure=departure, past=past)


def localize(tz, naive):
    """Attach tz to a naive local datetime (pytz and zoneinfo time zones)."""
    if hasattr(tz, "localize"):
        return tz.normalize(tz.localize(naive))
    return naive.replace(tzinfo=tz)


def day_trips(variants, day, holidays, special_dates):
    """{(dep_minutes, arr_minutes)} of all trips running on service day `day`
    (a day number) from each variant's from_index to its to_index."""
    weekday = ttp_parse.service_weekday(day, holidays)
    trips = set()
    for v in variants:
        v_weekday = ttp_parse.variant_weekday(v, day, weekday, special_dates)
        if v_weekday is None:
            continue
        if v.boarding and (v.boarding[v.from_index] == "2" or v.boarding[v.to_index] == "1"):
            continue  # alighting-only departure stop or boarding-only destination
        tt = ttp_db.decode_variant(v.times_enc, v.stop_count)
        i, k = v.from_index, v.to_index
        for trip in range(tt.trip_count):
            if not ttp_parse.trip_runs(tt, trip, day, v_weekday):
                continue
            if not (ttp_parse.serves(tt, i, trip) and ttp_parse.serves(tt, k, trip)):
                continue
            dep, arr = tt.times[i][trip], tt.times[k][trip]
            if arr >= dep:
                trips.add((dep, arr))
    return trips


def departures_on(variants, special_dates, service_date, holidays):
    """Sorted (dep, arr) naive wall-clock datetimes of one service day."""
    midnight = datetime.combine(service_date, time())
    return sorted((midnight + timedelta(minutes=dep), midnight + timedelta(minutes=arr))
                  for dep, arr in day_trips(variants, ttp_parse.day_number(service_date), holidays, special_dates))


def required_special_dates(variants):
    """Special date set ids build_rows needs: the holiday set plus the variants' sets."""
    ids = {ttp_parse.HOLIDAY_SET_ID}
    for v in variants:
        ids.update(set_id for set_id, _ in v.special_dates)
    return ids


def build_rows(variants, special_dates, now, count, max_days=MAX_DAYS):
    """Rows for one column of `count` lines at time `now` (an aware datetime in the
    timetable's time zone)."""
    if count <= 0:
        return []
    tz = now.tzinfo
    wall_now = now.replace(tzinfo=None, second=0, microsecond=0)
    today = wall_now.date()
    holidays = ttp_parse.holiday_days(special_dates, {today.year - 1, today.year, today.year + 1})

    departures = []
    upcoming = 0
    for offset in range(-1, max_days + 1):  # yesterday: trips after midnight of night buses
        new = departures_on(variants, special_dates, today + timedelta(days=offset), holidays)
        departures.extend(new)
        upcoming += sum(1 for dep, _ in new if dep >= wall_now)
        if offset >= 0 and upcoming >= count:
            break
    departures = sorted(set(departures))

    past = [d for d in departures if d[0] < wall_now]
    future = [d for d in departures if d[0] >= wall_now]

    def trip(d, past=False):
        return Row.trip(Departure(localize(tz, d[0]), localize(tz, d[1])), past=past)

    rows = []
    if past:
        rows.append(trip(past[-1], past=True))
    shown_day = today
    if not future or future[0][0] - wall_now > NO_SERVICE_GAP:
        rows.append(Row(MESSAGE, until=localize(tz, future[0][0]) if future else None))
        if future:
            shown_day = future[0][0].date()  # the message already names the day

    for d in future:
        if len(rows) >= count:
            break
        if d[0].date() != shown_day:
            if len(rows) + 1 >= count:
                break  # never end a column on a separator
            rows.append(Row(SEPARATOR, day=d[0].date()))
            shown_day = d[0].date()
        rows.append(trip(d))
    return rows[:count]


def split_columns(rows, per_column, columns):
    """Split one continuous row list into `columns` lists (single-route layout, D7)."""
    return [rows[i * per_column:(i + 1) * per_column] for i in range(columns)]
