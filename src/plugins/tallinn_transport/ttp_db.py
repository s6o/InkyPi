"""Local SQLite copy of the TTP data (see PLAN.md section 4).

The database is rebuilt as a whole on every import: written to a temporary file
and moved over the live one with os.replace(), so readers (the settings API in
the web thread, rendering in the refresh thread) never see a half-written file.
After import the database is read-only; download bookkeeping (ETags, last check)
lives in a separate state file managed by ttp_fetch.

Timetables are stored encoded (one line per variant, decoded on demand with
ttp_parse.explode_times): fully decoded they would be ~1M rows, too slow to
import on a Pi Zero, while the encoded line holds every departure and arrival.
"""

import os
import re
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass
from functools import lru_cache

from plugins.tallinn_transport import ttp_parse

SCHEMA_VERSION = "2"  # 2: night buses excluded (PLAN.md D12); older DBs are re-imported

SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE stops (
  id      TEXT PRIMARY KEY,
  siri_id TEXT,
  name    TEXT NOT NULL,
  lat     REAL,
  lng     REAL
);

CREATE TABLE routes (
  id        INTEGER PRIMARY KEY,
  transport TEXT NOT NULL,
  num       TEXT NOT NULL,
  sort_key  TEXT NOT NULL,
  UNIQUE (transport, num)
);

CREATE TABLE variants (
  id            INTEGER PRIMARY KEY,
  route_id      INTEGER NOT NULL REFERENCES routes(id),
  seq           INTEGER NOT NULL,
  tag           TEXT NOT NULL,
  name          TEXT NOT NULL,
  direction     TEXT NOT NULL,
  is_main       INTEGER NOT NULL,
  weekdays      TEXT,
  special_dates TEXT,
  boarding      TEXT,
  times_enc     TEXT NOT NULL
);
CREATE INDEX variants_route ON variants(route_id, direction);

CREATE TABLE variant_stops (
  variant_id INTEGER NOT NULL REFERENCES variants(id),
  seq        INTEGER NOT NULL,
  stop_id    TEXT NOT NULL,
  PRIMARY KEY (variant_id, seq)
);
CREATE INDEX variant_stops_stop ON variant_stops(stop_id);

CREATE TABLE special_dates (set_id TEXT NOT NULL, day INTEGER NOT NULL, PRIMARY KEY (set_id, day));
CREATE TABLE special_weekdays (day INTEGER PRIMARY KEY, weekday INTEGER NOT NULL);
"""

# Sanity limits for an import: a truncated or garbage download must not replace good data.
MIN_STOPS = 100
MIN_ROUTES = 10


def natural_key(num):
    """'2' < '10' < '24' < '24A' < 'T1': zero-pad digit runs."""
    return re.sub(r"\d+", lambda m: m.group().zfill(5), num)


@dataclass
class VariantRow:
    """A variant serving a departure -> destination stop pair."""
    id: int
    tag: str
    name: str
    direction: str
    special_dates: list      # [(set_id, weekday)]
    stop_count: int
    times_enc: str
    from_index: int
    to_index: int
    boarding: str = ""

    def as_variant(self):
        """Minimal ttp_parse.Variant for the day-type helpers."""
        return ttp_parse.Variant(num="", transport="", tag=self.tag, name=self.name, weekdays="",
                                 special_dates=self.special_dates, stops=[], boarding=self.boarding,
                                 times=self.times_enc, direction=self.direction)


def _encode_special(pairs):
    return ",".join(f"{s},{w}" for s, w in pairs)


def _decode_special(text):
    values = text.split(",") if text else []
    return list(zip(values[0::2], values[1::2]))


# --------------------------------------------------------------------- import
def build_db(path, stops_text, routes_text, source_info=None):
    """Parse both TTP files and atomically (re)create the database at `path`.

    Raises ValueError when the data fails to parse or looks incomplete; the
    existing database is left untouched in that case. Returns the meta dict."""
    stops = ttp_parse.parse_stops(stops_text)
    routes = ttp_parse.parse_routes(routes_text)
    routes.variants = [v for v in routes.variants if v.transport in ttp_parse.TRANSPORT_TYPES]
    ttp_parse.assign_directions(routes.variants)

    route_keys = {(v.transport, v.num) for v in routes.variants}
    if len(stops) < MIN_STOPS or len(route_keys) < MIN_ROUTES:
        raise ValueError(f"TTP data looks incomplete: {len(stops)} stops, {len(route_keys)} routes")

    # Decode every timetable once: validates the data and yields its validity end.
    valid_until = 0
    unbounded = False
    for v in routes.variants:
        tt = ttp_parse.explode_times(v.times, len(v.stops))
        if len(tt.times) < len(v.stops) or not tt.trip_count:
            raise ValueError(f"Timetable of route {v.transport} {v.num} {v.tag} does not match its stops")
        for vt in tt.valid_to:
            if vt:
                valid_until = max(valid_until, vt)
            else:
                unbounded = True

    meta = {
        "schema_version": SCHEMA_VERSION,
        "imported_at": str(int(time.time())),
        "valid_until": "" if unbounded or not valid_until else str(valid_until),
        "stop_count": str(len(stops)),
        "route_count": str(len(route_keys)),
        "variant_count": str(len(routes.variants)),
    }
    meta.update({k: str(v) for k, v in (source_info or {}).items()})

    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    if os.path.exists(tmp):
        os.remove(tmp)
    try:
        with closing(sqlite3.connect(tmp)) as db:
            db.executescript(SCHEMA)
            db.executemany("INSERT INTO meta VALUES (?, ?)", meta.items())
            db.executemany("INSERT INTO stops VALUES (?, ?, ?, ?, ?)",
                           ((s.id, s.siri_id, s.name, s.lat, s.lng) for s in stops.values()))

            route_ids = {}
            for transport, num in sorted(route_keys, key=lambda k: (k[0], natural_key(k[1]))):
                cur = db.execute("INSERT INTO routes (transport, num, sort_key) VALUES (?, ?, ?)",
                                 (transport, num, natural_key(num)))
                route_ids[(transport, num)] = cur.lastrowid

            for seq, v in enumerate(routes.variants):
                cur = db.execute(
                    "INSERT INTO variants (route_id, seq, tag, name, direction, is_main, weekdays,"
                    " special_dates, boarding, times_enc) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (route_ids[(v.transport, v.num)], seq, v.tag, v.name, v.direction, int(v.is_main),
                     v.weekdays, _encode_special(v.special_dates), v.boarding, v.times))
                db.executemany("INSERT INTO variant_stops VALUES (?, ?, ?)",
                               ((cur.lastrowid, i, sid) for i, sid in enumerate(v.stops)))

            db.executemany("INSERT INTO special_dates VALUES (?, ?)",
                           ((sid, d) for sid, days in routes.special_dates.items() for d in days))
            db.executemany("INSERT INTO special_weekdays VALUES (?, ?)", routes.special_weekdays.items())
            db.commit()
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return meta


# --------------------------------------------------------------------- queries
class TTPStore:
    """Read access to the local database. Opens a short-lived connection per call."""

    def __init__(self, path):
        self.path = path

    def _connect(self):
        db = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True, timeout=10)
        db.row_factory = sqlite3.Row
        return closing(db)

    def is_ready(self):
        if not os.path.isfile(self.path):
            return False
        try:
            with self._connect() as db:
                row = db.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
                return bool(row) and row[0] == SCHEMA_VERSION
        except sqlite3.Error:
            return False

    def meta(self):
        with self._connect() as db:
            return {r["key"]: r["value"] for r in db.execute("SELECT key, value FROM meta")}

    def routes(self, transport):
        """[{num, name}] of a transport type, naturally sorted; name = first main direction."""
        with self._connect() as db:
            rows = db.execute(
                "SELECT r.num, (SELECT v.name FROM variants v WHERE v.route_id = r.id AND v.is_main"
                "  ORDER BY v.direction != 'a-b', v.seq LIMIT 1) AS name"
                " FROM routes r WHERE r.transport = ? ORDER BY r.sort_key", (transport,))
            return [{"num": r["num"], "name": r["name"] or ""} for r in rows]

    def directions(self, transport, num):
        """[{key, name}] main directions of a route ('a-b' first)."""
        with self._connect() as db:
            rows = db.execute(
                "SELECT v.direction, v.name FROM variants v JOIN routes r ON r.id = v.route_id"
                " WHERE r.transport = ? AND r.num = ? AND v.is_main"
                " ORDER BY v.direction != 'a-b', v.direction != 'b-a', v.seq", (transport, num))
            return [{"key": r["direction"], "name": r["name"]} for r in rows]

    def stops(self, transport, num, direction):
        """[{id, name}] stops of a main direction in travel order."""
        with self._connect() as db:
            rows = db.execute(
                "SELECT vs.stop_id, s.name FROM variants v JOIN routes r ON r.id = v.route_id"
                " JOIN variant_stops vs ON vs.variant_id = v.id LEFT JOIN stops s ON s.id = vs.stop_id"
                " WHERE r.transport = ? AND r.num = ? AND v.direction = ? AND v.is_main"
                " ORDER BY vs.seq", (transport, num, direction))
            return [{"id": r["stop_id"], "name": r["name"] or r["stop_id"]} for r in rows]

    def stop_names(self, ids):
        ids = list(ids)
        if not ids:
            return {}
        with self._connect() as db:
            rows = db.execute(f"SELECT id, name FROM stops WHERE id IN ({','.join('?' * len(ids))})", ids)
            return {r["id"]: r["name"] for r in rows}

    def route_name(self, transport, num, direction):
        with self._connect() as db:
            row = db.execute(
                "SELECT v.name FROM variants v JOIN routes r ON r.id = v.route_id"
                " WHERE r.transport = ? AND r.num = ? AND v.direction = ? AND v.is_main LIMIT 1",
                (transport, num, direction)).fetchone()
            return row["name"] if row else None

    def variants_for_pair(self, transport, num, from_stop, to_stop):
        """All variants of a route that pass from_stop and later to_stop (any direction
        group: the reverse direction uses other platform ids, so it never matches)."""
        with self._connect() as db:
            rows = db.execute(
                "SELECT v.id, v.tag, v.name, v.direction, v.special_dates, v.boarding, v.times_enc,"
                "  (SELECT COUNT(*) FROM variant_stops c WHERE c.variant_id = v.id) AS stop_count,"
                "  a.seq AS from_index, b.seq AS to_index"
                " FROM variants v JOIN routes r ON r.id = v.route_id"
                " JOIN variant_stops a ON a.variant_id = v.id AND a.stop_id = ?"
                " JOIN variant_stops b ON b.variant_id = v.id AND b.stop_id = ? AND b.seq > a.seq"
                " WHERE r.transport = ? AND r.num = ?"
                " ORDER BY v.seq, a.seq, b.seq", (from_stop, to_stop, transport, num))
            result, seen = [], set()
            for r in rows:
                if r["id"] in seen:  # a stop visited twice (loop route): keep the first pairing
                    continue
                seen.add(r["id"])
                result.append(VariantRow(r["id"], r["tag"], r["name"], r["direction"],
                                         _decode_special(r["special_dates"]), r["stop_count"],
                                         r["times_enc"], r["from_index"], r["to_index"],
                                         r["boarding"] or ""))
            return result

    def special_dates(self, set_ids=None):
        """{set_id: set(day numbers)}; only the given sets when set_ids is passed
        (loading all ~6000 rows costs ~0.7 s on a Pi Zero)."""
        query, params = "SELECT set_id, day FROM special_dates", ()
        if set_ids is not None:
            set_ids = sorted(set(set_ids))
            if not set_ids:
                return {}
            query += f" WHERE set_id IN ({','.join('?' * len(set_ids))})"
            params = set_ids
        out = {}
        with self._connect() as db:
            for set_id, day in db.execute(query, params):
                out.setdefault(set_id, set()).add(day)
        return out


@lru_cache(maxsize=32)
def decode_variant(times_enc, stop_count):
    """Decoded timetable of a variant; keyed on the encoded line itself, so a data
    update can never serve a stale decode."""
    return ttp_parse.explode_times(times_enc, stop_count)
