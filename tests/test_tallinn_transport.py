"""Tallinn transport plugin: TTP data parsing, local database and data refresh.

Fixtures in tests/fixtures/ttp/ are a trimmed excerpt of the live TTP data
(2026-11-24 export) made with src/plugins/tallinn_transport/tools/make_fixtures.py:
routes 1, 9, 27, 91 (night bus: parsed, but excluded from the database), T1 and T5
plus the stops they use.
"""

import os
import re
from datetime import date

import pytest

from plugins.tallinn_transport import ttp_db, ttp_fetch
from plugins.tallinn_transport import ttp_parse as P

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures", "ttp")


def _read(name):
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as f:
        return f.read()


@pytest.fixture(scope="module")
def routes_text():
    return _read("routes.txt")


@pytest.fixture(scope="module")
def stops_text():
    return _read("stops.txt")


@pytest.fixture(scope="module")
def routes(routes_text):
    data = P.parse_routes(routes_text)
    P.assign_directions(data.variants)
    return data


def _variant(data, num, tag):
    return next(v for v in data.variants if v.num == num and v.tag == tag)


def hhmm(minutes):
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


# --------------------------------------------------------------------- explode_times
def test_explode_times_synthetic():
    # 3 trips starting 05:00, 06:00, 07:00; all valid; weekdays 12345,12345,6;
    # stop 2: +3 min for all; stop 3: +4 for the first trip, +5 for the rest.
    tt = P.explode_times("300,60,60,,0,,0,,12345,2,6,,3,,4,1,6,", stop_count=3)
    assert tt.times == [[300, 360, 420], [303, 363, 423], [307, 368, 428]]
    assert tt.weekdays == ["12345", "12345", "6"]
    assert tt.valid_from == [0, 0, 0] and tt.valid_to == [0, 0, 0]


def test_explode_times_run_length_validity():
    tt = P.explode_times("300,60,60,,20000,2,20100,,0,1,20200,,7,,2,", stop_count=2)
    assert tt.valid_from == [20000, 20000, 20100]
    assert tt.valid_to == [0, 20200, 20200]
    assert tt.weekdays == ["7", "7", "7"]
    assert tt.times[1] == [302, 362, 302 + 60 + 60]


def test_explode_times_night_start_after_midnight():
    tt = P.explode_times("1450,30,,0,,0,,67,,", stop_count=1)
    assert tt.times[0] == [10, 40]


def test_explode_times_skips_trip_id_sections():
    tt = P.explode_times("300,60,,0,,0,,12345,,5,7,,A1,A2,,3,", stop_count=2, has_trip_ids=True)
    assert tt.times == [[300, 360], [303, 363]]


def test_route_1_first_weekday_trip(routes):
    v = _variant(routes, "1", "a-b")
    tt = P.explode_times(v.times, len(v.stops))
    assert len(v.stops) == 37 and len(tt.times) == 37
    first = next(j for j in range(tt.trip_count) if tt.weekdays[j] == "12345")
    assert (hhmm(tt.times[0][first]), hhmm(tt.times[1][first])) == ("05:25", "05:26")
    assert hhmm(tt.times[-1][first]) == "06:19"  # arrival at Viimsi
    assert set(tt.weekdays) == {"12345", "6", "7"}


def test_t5_trips_ending_early_do_not_serve_last_stop(routes):
    v = _variant(routes, "T5", "a-b")
    tt = P.explode_times(v.times, len(v.stops))
    last = len(v.stops) - 1
    short = [j for j in range(tt.trip_count) if not P.serves(tt, last, j)]
    assert short and all(P.serves(tt, last - 1, j) for j in short)


# --------------------------------------------------------------------- stops
def test_parse_stops_fixture(stops_text, routes):
    stops = P.parse_stops(stops_text)
    assert stops["04401-1"].name == "Vana-Pääsküla"
    assert stops["04401-1"].siri_id == "952"
    assert stops["04401-1"].lat == pytest.approx(59.35608)
    assert all(s in stops for v in routes.variants for s in v.stops)


def test_parse_stops_inherits_names_and_skips_aggregates():
    text = ("﻿ID;SiriID;Lat;Lng;Stops;Name;Info\n"
            "a1-1;;5900000;2400000;1-1,1-2;Station;0\n"
            "1-1;10;5900000;2400000;1-2;Kesklinn;0\n"
            "1-2;11;5900100;2400100;1-1\n"
            "2-1;12;5900200;2400200;;0\n")
    stops = P.parse_stops(text)
    assert set(stops) == {"1-1", "1-2", "2-1"}
    assert stops["1-2"].name == "Kesklinn"
    assert stops["2-1"].name == ""  # '0' = explicitly empty


def test_parse_stops_rejects_bad_header():
    with pytest.raises(ValueError):
        P.parse_stops("ID;Foo\n1;2\n")


# --------------------------------------------------------------------- routes
@pytest.mark.parametrize("num, transport, expected", [
    ("91", "bus", "nightbus"), ("96", "bus", "nightbus"), ("9", "bus", "bus"),
    ("90", "bus", "nightbus"), ("100", "bus", "bus"), ("T1", "tram", "tram"), ("24A", "bus", "bus"),
])
def test_classify_transport(num, transport, expected):
    assert P.classify_transport(num, transport) == expected


def test_parse_routes_inheritance(routes):
    keys = {(v.transport, v.num) for v in routes.variants}
    assert keys == {("bus", "1"), ("bus", "9"), ("bus", "27"), ("nightbus", "91"), ("tram", "T1"), ("tram", "T5")}
    assert [v.tag for v in routes.variants if v.num == "1"] == ["a-b", "a-b1", "a1-b", "b-a", "b-a2", "b1-a"]
    assert _variant(routes, "1", "b-a2").name == "Viimsi - Hobujaama"
    assert _variant(routes, "1", "a-b").special_dates == [("1", "7")]
    assert _variant(routes, "91", "a-b").special_dates == [("1", "0")]


def test_parse_routes_special_dates(routes):
    holidays = routes.special_dates[P.HOLIDAY_SET_ID]
    assert P.day_number(date(2026, 12, 24)) in holidays
    assert P.day_number(date(2027, 5, 1)) in holidays
    assert routes.special_weekdays  # collected, but not applied (PLAN.md S1 finding 1)


def test_parse_routes_rejects_empty():
    with pytest.raises(ValueError):
        P.parse_routes("")


# --------------------------------------------------------------------- directions
def test_assign_directions_route_1(routes):
    got = {v.tag: (v.direction, v.is_main) for v in routes.variants if v.num == "1"}
    assert got == {"a-b": ("a-b", True), "a-b1": ("a-b", False), "a1-b": ("a-b", False),
                   "b-a": ("b-a", True), "b-a2": ("b-a", False), "b1-a": ("b-a", False)}


def test_assign_directions_branch_and_alternate_path(routes):
    assert _variant(routes, "27", "a-c").direction == "a-b"
    assert not _variant(routes, "27", "a-c").is_main
    assert _variant(routes, "9", "a-b1").direction == "a-b"  # partly different path


def _v(tag, stops, num="X"):
    return P.Variant(num=num, transport="bus", tag=tag, name=tag, weekdays="", special_dates=[],
                     stops=stops, boarding="", times="")


def test_assign_directions_without_main_tags():
    vs = P.assign_directions([_v("x-y", ["1", "2", "3", "4"]), _v("y-x", ["5", "6", "7", "1"]),
                              _v("x-y1", ["1", "2", "3"])])
    assert [(v.direction, v.is_main) for v in vs] == [("x-y", True), ("y-x", True), ("x-y", False)]


def test_assign_directions_shared_terminal_is_not_enough():
    vs = P.assign_directions([_v("a-b", ["1", "2", "3"]), _v("b-a", ["4", "5", "1"]), _v("a-c", ["1", "8", "9"])])
    assert vs[2].is_main and vs[2].direction == "a-c"


# --------------------------------------------------------------------- day types
def test_service_weekday_holidays(routes):
    hol = P.holiday_days(routes.special_dates, {2026, 2027})
    assert P.service_weekday(P.day_number(date(2026, 12, 24)), hol) == 7  # Thursday, Christmas Eve
    assert P.service_weekday(P.day_number(date(2027, 2, 24)), hol) == 7   # Independence Day
    assert P.service_weekday(P.day_number(date(2026, 12, 5)), hol) == 6
    assert P.service_weekday(P.day_number(date(2026, 12, 2)), hol) == 3


def test_service_weekday_ignores_weekday_override_rows(routes):
    hol = P.holiday_days(routes.special_dates, {2026, 2027, 2028, 2029, 2030})
    for day in list(routes.special_weekdays)[:50]:
        if day not in hol:
            assert P.service_weekday(day, hol) == P.from_day_number(day).isoweekday()


def test_variant_weekday_special_dates(routes):
    christmas = P.day_number(date(2026, 12, 24))
    normal = P.day_number(date(2026, 12, 2))
    sd = routes.special_dates
    assert P.variant_weekday(_variant(routes, "91", "a-b"), christmas, 7, sd) is None
    assert P.variant_weekday(_variant(routes, "1", "a-b"), christmas, 7, sd) == 7
    assert P.variant_weekday(_variant(routes, "1", "a-b"), normal, 3, sd) == 3
    wildcard = _v("a-b", [])
    wildcard.special_dates = [("1", "*")]
    assert P.variant_weekday(wildcard, christmas, 7, sd) == 7


def test_trip_runs_validity_and_weekdays():
    tt = P.Timetable(times=[[300, 360, 420]], weekdays=["12345", "6", "02"],
                     valid_from=[100, 0, 100], valid_to=[200, 0, 0])
    assert P.trip_runs(tt, 0, 100, 1) and P.trip_runs(tt, 0, 200, 5)  # inclusive bounds
    assert not P.trip_runs(tt, 0, 99, 1) and not P.trip_runs(tt, 0, 201, 1)
    assert not P.trip_runs(tt, 0, 150, 6)
    assert P.trip_runs(tt, 1, 150, 6) and not P.trip_runs(tt, 1, 150, 7)
    assert P.trip_runs(tt, 2, 102, 3) and not P.trip_runs(tt, 2, 103, 3)  # every 2nd day


def test_private_trips_never_run():
    tt = P.Timetable(times=[[300]], weekdays=["1234567"], valid_from=[40000 + 100], valid_to=[0])
    assert not P.trip_runs(tt, 0, 20800, 1)


# --------------------------------------------------------------------- database
@pytest.fixture
def small_limits(monkeypatch):
    monkeypatch.setattr(ttp_db, "MIN_STOPS", 10)
    monkeypatch.setattr(ttp_db, "MIN_ROUTES", 3)


@pytest.fixture
def db_path(tmp_path, stops_text, routes_text, small_limits):
    path = str(tmp_path / "ttp.sqlite")
    ttp_db.build_db(path, stops_text, routes_text, {"routes.txt_last_modified": "x"})
    return path


def test_build_db_and_queries(db_path):
    store = ttp_db.TTPStore(db_path)
    assert store.is_ready()
    meta = store.meta()
    assert meta["route_count"] == "5" and meta["routes.txt_last_modified"] == "x"

    assert [r["num"] for r in store.routes("bus")] == ["1", "9", "27"]
    assert store.routes("bus")[0]["name"] == "Vana-Pääsküla - Viru - Viimsi"
    assert store.routes("nightbus") == []  # night buses excluded (PLAN D12)
    assert store.routes("trol") == []

    assert store.directions("bus", "1") == [
        {"key": "a-b", "name": "Vana-Pääsküla - Viru - Viimsi"},
        {"key": "b-a", "name": "Viimsi - Viru - Vana-Pääsküla"}]
    stops = store.stops("bus", "1", "a-b")
    assert len(stops) == 37 and stops[0] == {"id": "04401-1", "name": "Vana-Pääsküla"}
    assert store.route_name("bus", "1", "b-a") == "Viimsi - Viru - Vana-Pääsküla"
    assert store.stop_names(["04401-1"]) == {"04401-1": "Vana-Pääsküla"}


def test_variants_for_pair_merges_short_turns(db_path):
    store = ttp_db.TTPStore(db_path)
    stops = [s["id"] for s in store.stops("bus", "1", "a-b")]
    rows = store.variants_for_pair("bus", "1", stops[0], stops[5])
    assert {r.tag for r in rows} == {"a-b", "a-b1"}
    ab = next(r for r in rows if r.tag == "a-b")
    assert (ab.from_index, ab.to_index, ab.stop_count) == (0, 5, 37)
    assert ab.special_dates == [("1", "7")]
    tt = ttp_db.decode_variant(ab.times_enc, ab.stop_count)
    assert len(tt.times) == 37

    assert store.variants_for_pair("bus", "1", stops[5], stops[0]) == []  # wrong order
    assert store.variants_for_pair("bus", "9", stops[0], stops[5]) == []  # other route


def test_build_db_failure_keeps_existing_db(db_path, stops_text):
    with pytest.raises(ValueError):
        ttp_db.build_db(db_path, stops_text, "RouteNum;Authority;Transport;RouteType;RouteName;RouteStops\n")
    assert ttp_db.TTPStore(db_path).is_ready()
    assert not os.path.exists(db_path + ".tmp")


def test_build_db_rejects_incomplete_data(tmp_path, stops_text, routes_text):
    path = str(tmp_path / "ttp.sqlite")
    with pytest.raises(ValueError, match="incomplete"):
        ttp_db.build_db(path, stops_text, routes_text)  # default limits: fixture is too small
    assert not os.path.exists(path)


def test_store_not_ready(tmp_path):
    assert not ttp_db.TTPStore(str(tmp_path / "missing.sqlite")).is_ready()
    bogus = tmp_path / "bogus.sqlite"
    bogus.write_text("not a database")
    assert not ttp_db.TTPStore(str(bogus)).is_ready()


@pytest.mark.parametrize("nums, expected", [
    (["10", "2", "24A", "24", "1"], ["1", "2", "10", "24", "24A"]),
    (["T6", "T1"], ["T1", "T6"]),
])
def test_natural_key(nums, expected):
    assert sorted(nums, key=ttp_db.natural_key) == expected


# --------------------------------------------------------------------- fetch
class FakeResponse:
    def __init__(self, status, text="", headers=None):
        self.status_code = status
        self.content = text.encode("utf-8")
        self.headers = headers or {}


class FakeSession:
    """Serves the fixture files; `responses` overrides by file name (status or exception)."""

    def __init__(self, files):
        self.files = files
        self.calls = []
        self.responses = {}

    def get(self, url, headers=None, timeout=None):
        name = url.rsplit("/", 1)[1]
        self.calls.append((name, dict(headers or {})))
        override = self.responses.get(name)
        if isinstance(override, Exception):
            raise override
        if override == 304 or (override is None and headers and headers.get("If-None-Match") == f'"{name}-v1"'):
            return FakeResponse(304)
        if isinstance(override, int) and override != 200:
            return FakeResponse(override)
        return FakeResponse(200, "﻿" + self.files[name],
                            {"ETag": f'"{name}-v1"', "Last-Modified": "Tue, 24 Nov 2026 14:39:12 GMT"})


class Clock:
    def __init__(self, t=1_800_000_000):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def fetcher(tmp_path, stops_text, routes_text, small_limits):
    session = FakeSession({"routes.txt": routes_text, "stops.txt": stops_text})
    clock = Clock()
    sleeps = []
    data = ttp_fetch.TTPData(str(tmp_path / "cache"), session=session, clock=clock, sleep=sleeps.append)
    return data, session, clock, sleeps


def test_first_download_builds_db(fetcher):
    data, session, clock, sleeps = fetcher
    status = data.ensure_data()
    assert status["ready"] and status["last_check"] == clock.t and not status["stale"]
    assert [c[0] for c in session.calls] == ["routes.txt", "stops.txt"]
    assert len(sleeps) == 1 and 0.5 <= sleeps[0] <= 2.0
    for _, headers in session.calls:
        assert headers["User-Agent"].startswith("Mozilla/5.0") and "Firefox" in headers["User-Agent"]
        assert "If-None-Match" not in headers
    state = data.load_state()
    assert state["files"]["routes.txt"]["etag"] == '"routes.txt-v1"' and state["data_version"] == 1
    assert os.path.isfile(os.path.join(data.cache_dir, "routes.txt"))


def test_no_request_within_max_age(fetcher):
    data, session, clock, _ = fetcher
    data.ensure_data()
    clock.t += ttp_fetch.MAX_AGE - 1
    data.ensure_data()
    assert len(session.calls) == 2


def test_conditional_get_not_modified_keeps_db(fetcher):
    data, session, clock, _ = fetcher
    data.ensure_data()
    imported = data.store.meta()["imported_at"]
    clock.t += ttp_fetch.MAX_AGE + 1
    status = data.ensure_data()
    assert [h.get("If-None-Match") for _, h in session.calls[2:]] == ['"routes.txt-v1"', '"stops.txt-v1"']
    assert "If-Modified-Since" in session.calls[2][1]
    assert data.load_state()["data_version"] == 1 and data.store.meta()["imported_at"] == imported
    assert status["last_check"] == clock.t


def test_one_file_changed_rebuilds_from_cached_copy(fetcher):
    data, session, clock, _ = fetcher
    data.ensure_data()
    clock.t += ttp_fetch.MAX_AGE + 1
    session.responses = {"routes.txt": 200, "stops.txt": 304}
    data.ensure_data()
    assert data.load_state()["data_version"] == 2
    assert data.store.is_ready()


def test_error_with_existing_db_keeps_data_and_backs_off(fetcher):
    data, session, clock, _ = fetcher
    data.ensure_data()
    clock.t += ttp_fetch.MAX_AGE + 1
    session.responses = {"routes.txt": ConnectionError("offline")}
    status = data.ensure_data()
    assert status["ready"] and "offline" in status["last_error"]
    calls = len(session.calls)

    clock.t += ttp_fetch.RETRY_AFTER - 1
    data.ensure_data()
    assert len(session.calls) == calls  # backing off

    clock.t += 2
    session.responses = {}
    status = data.ensure_data()
    assert len(session.calls) > calls and status["last_error"] is None


def test_http_error_without_db_raises(fetcher):
    data, session, _, _ = fetcher
    session.responses = {"routes.txt": 503}
    with pytest.raises(RuntimeError, match="HTTP 503"):
        data.ensure_data()
    assert not data.store.is_ready()
    assert "503" in data.load_state()["last_error"]


def test_bad_data_without_db_raises(fetcher):
    data, session, _, _ = fetcher
    session.files["routes.txt"] = "garbage"
    with pytest.raises(RuntimeError):
        data.ensure_data()


def test_force_checks_even_when_fresh(fetcher):
    data, session, _, _ = fetcher
    data.ensure_data()
    data.ensure_data(force=True)
    assert len(session.calls) == 4


def test_status_stale_and_validity(fetcher):
    data, _, clock, _ = fetcher
    data.ensure_data()
    clock.t += ttp_fetch.STALE_AFTER + 1
    status = data.status()
    assert status["stale"]
    assert status["valid_until"] is None or status["valid_until"] > P.day_number(date(2026, 11, 1))


# --------------------------------------------------------------------- plugin API + settings page
from jinja2 import ChoiceLoader, FileSystemLoader  # noqa: E402

from plugins.tallinn_transport.tallinn_transport import TallinnTransport  # noqa: E402

PLUGIN_CONFIG = {"display_name": "Tallinn Transport", "id": "tallinn_transport", "class": "TallinnTransport"}


@pytest.fixture
def plugin(tmp_path, stops_text, routes_text, small_limits):
    p = TallinnTransport(PLUGIN_CONFIG)
    session = FakeSession({"routes.txt": routes_text, "stops.txt": stops_text})
    p._data = ttp_fetch.TTPData(str(tmp_path / "cache"), session=session, sleep=lambda s: None)
    p._session = session
    return p


def test_api_before_download(plugin):
    assert plugin.handle_api("status", {}, "GET")["ready"] is False
    with pytest.raises(RuntimeError):
        plugin.handle_api("routes", {"transport": "bus"}, "GET")


def test_api_refresh_then_queries(plugin):
    status = plugin.handle_api("refresh", {}, "POST")
    assert status["ready"]
    assert [r["num"] for r in plugin.handle_api("routes", {"transport": "tram"}, "GET")] == ["T1", "T5"]
    assert [d["key"] for d in plugin.handle_api("directions", {"transport": "bus", "route": "1"}, "GET")] == ["a-b", "b-a"]
    stops = plugin.handle_api("stops", {"transport": "bus", "route": "1", "direction": "b-a"}, "GET")
    assert stops[0]["name"] == "Krillimäe" and stops[-1]["name"] == "Vana-Pääsküla"


def test_api_manual_refresh_rate_limited(plugin):
    plugin.handle_api("refresh", {}, "POST")
    plugin.handle_api("refresh", {}, "POST")
    assert len(plugin._session.calls) == 2  # second click within a minute: no new requests


@pytest.mark.parametrize("action, args, method, error", [
    ("routes", {}, "GET", ValueError),
    ("routes", {"transport": "ferry"}, "GET", ValueError),
    ("routes", {"transport": "nightbus"}, "GET", ValueError),  # excluded (PLAN D12)
    ("directions", {"transport": "bus"}, "GET", ValueError),
    ("stops", {"transport": "bus", "route": "1"}, "GET", ValueError),
    ("routes", {"transport": "bus"}, "POST", NotImplementedError),
    ("refresh", {}, "GET", NotImplementedError),
    ("nonsense", {}, "GET", NotImplementedError),
])
def test_api_rejects_bad_requests(plugin, action, args, method, error):
    plugin.handle_api("refresh", {}, "POST")
    with pytest.raises(error):
        plugin.handle_api(action, args, method)


class PageConfig:
    """Just enough device config for the /plugin/<id> settings page."""

    def __init__(self, settings=None):
        self.settings = settings

    def get_plugin(self, plugin_id):
        return PLUGIN_CONFIG if plugin_id == "tallinn_transport" else None

    def get_config(self, key, default=None):
        if key == "last_plugin_settings" and self.settings:
            return {"tallinn_transport": self.settings}
        return default

    def get_playlist_manager(self):
        class Manager:
            def get_playlist_names(self):
                return ["Default"]

            def find_plugin(self, plugin_id, name):
                return None
        return Manager()


def _page_client(monkeypatch, plugin, settings=None):
    from blueprints.playlist import playlist_bp
    from blueprints.plugin import plugin_bp
    from plugins import plugin_registry
    from utils.web import InkyPiFlask

    monkeypatch.setitem(plugin_registry.PLUGIN_CLASSES, "tallinn_transport", plugin)
    src = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
    app = InkyPiFlask("inkypi_test", root_path=src)
    app.jinja_loader = ChoiceLoader([FileSystemLoader(os.path.join(src, "templates")),
                                     FileSystemLoader(os.path.join(src, "plugins"))])
    app.register_blueprint(plugin_bp)
    app.register_blueprint(playlist_bp)
    app.config.update(DEVICE_CONFIG=PageConfig(settings))
    return app.test_client()


def test_settings_page_renders(monkeypatch, plugin):
    html = _page_client(monkeypatch, plugin).get("/plugin/tallinn_transport").get_data(as_text=True)
    assert 'id="ttpRouteList"' in html and 'name="fontSize"' in html
    assert '"/plugin/tallinn_transport/api/status"' in html
    assert re.search(r'<option value="x-large"\s*>Extra Large</option>', html)
    assert '"Tramm"' in html  # i18n table embedded as JSON
    assert "nightbus" not in html  # night buses excluded (PLAN D12)


def test_settings_page_api_over_http(monkeypatch, plugin):
    client = _page_client(monkeypatch, plugin)
    assert client.get("/plugin/tallinn_transport/api/routes?transport=bus").status_code == 503
    assert client.post("/plugin/tallinn_transport/api/refresh", json={}).get_json()["ready"]
    routes = client.get("/plugin/tallinn_transport/api/routes?transport=bus").get_json()
    assert routes[0] == {"num": "1", "name": "Vana-Pääsküla - Viru - Viimsi"}
    assert client.get("/plugin/tallinn_transport/api/routes?transport=ferry").status_code == 400


def test_settings_page_prefills_saved_settings(monkeypatch, plugin):
    saved = {"language": "et", "fontSize": "large", "transport[]": ["bus", "tram"], "route[]": ["1", "T1"],
             "direction[]": ["a-b", "b-a"], "fromStop[]": ["04401-1", "x"], "toStop[]": ["12601-1", "y"]}
    html = _page_client(monkeypatch, plugin, saved).get("/plugin/tallinn_transport").get_data(as_text=True)
    assert '"transport[]": ["bus", "tram"]' in html  # pluginSettings handed to the form script


# --------------------------------------------------------------------- schedule (step 6)
from datetime import datetime, timedelta  # noqa: E402
from zoneinfo import ZoneInfo  # noqa: E402

import pytz  # noqa: E402

from plugins.tallinn_transport import ttp_schedule as S  # noqa: E402

TALLINN = pytz.timezone("Europe/Tallinn")
VANA_PAASKULA, KOSMOS = "04401-1", "12601-1"


@pytest.fixture
def store(db_path):
    return ttp_db.TTPStore(db_path)


def _rows(store, transport, num, a, b, now, count=6, tz=TALLINN):
    variants = store.variants_for_pair(transport, num, a, b)
    now = tz.localize(now) if hasattr(tz, "localize") else now.replace(tzinfo=tz)
    return S.build_rows(variants, store.special_dates(), now, count)


def _trips(rows):
    return [(r.departure.dep.strftime("%H:%M"), r.departure.arr.strftime("%H:%M"), r.past)
            for r in rows if r.kind == S.TRIP]


def test_rows_match_live_siri_observation(store):
    # TTP's SIRI feed on Wed 2026-12-02 ~20:45 (spike S1): route 1 scheduled at
    # Vana-Pääsküla 21:01, 21:20, 21:40 and at Kosmos 21:10, 21:27, 21:46.
    rows = _rows(store, "bus", "1", VANA_PAASKULA, KOSMOS, datetime(2026, 12, 2, 20, 45), count=4)
    assert _trips(rows) == [("20:43", "21:10", True), ("21:01", "21:27", False),
                            ("21:20", "21:46", False), ("21:40", "22:06", False)]


def test_departure_at_now_is_upcoming(store):
    rows = _rows(store, "bus", "1", VANA_PAASKULA, KOSMOS, datetime(2026, 12, 2, 21, 1, 30), count=2)
    assert _trips(rows) == [("20:43", "21:10", True), ("21:01", "21:27", False)]


def test_rows_fill_exactly_count(store):
    for count in (1, 2, 7, 25):
        assert len(_rows(store, "bus", "1", VANA_PAASKULA, KOSMOS, datetime(2026, 12, 2, 12, 0), count)) == count
    assert _rows(store, "bus", "1", VANA_PAASKULA, KOSMOS, datetime(2026, 12, 2, 12, 0), 0) == []


def test_short_turn_trips_are_merged(store):
    # Route 1's only a-b1 short turn (Vana-Pääsküla - Viru) is the last weekday trip, 23:38.
    now = datetime(2026, 12, 2, 23, 0)
    merged = _rows(store, "bus", "1", VANA_PAASKULA, KOSMOS, now, count=4)
    main_only = S.build_rows([v for v in store.variants_for_pair("bus", "1", VANA_PAASKULA, KOSMOS) if v.tag == "a-b"],
                             store.special_dates(), TALLINN.localize(now), 4)
    assert ("23:38", "00:01", False) in _trips(merged)
    assert ("23:38", "00:01", False) not in _trips(main_only)
    deps = [r.departure.dep for r in merged if r.kind == S.TRIP]
    assert len(deps) == len(set(deps))


def test_rollover_to_next_day_with_separator(store):
    rows = _rows(store, "bus", "1", VANA_PAASKULA, KOSMOS, datetime(2026, 12, 2, 23, 50), count=4)
    assert [r.kind for r in rows] == [S.TRIP, S.SEPARATOR, S.TRIP, S.TRIP]
    assert rows[0].past and rows[1].day == date(2026, 12, 3)
    assert _trips(rows)[1:] == [("05:25", "05:47", False), ("05:39", "06:02", False)]


def test_column_never_ends_on_separator(store):
    rows = _rows(store, "bus", "1", VANA_PAASKULA, KOSMOS, datetime(2026, 12, 2, 23, 50), count=2)
    assert [r.kind for r in rows] == [S.TRIP, S.TRIP] or rows[-1].kind != S.SEPARATOR


def test_night_buses_are_not_imported(store):
    assert store.variants_for_pair("nightbus", "91", "21105-6", "10503-1") == []
    assert store.variants_for_pair("bus", "91", "21105-6", "10503-1") == []
    assert "nightbus" not in P.TRANSPORT_TYPES and "nightbus" in P.EXCLUDED_TRANSPORTS


def test_no_service_message_then_next_departures(store):
    # Route 1 with its holiday override switched to '0' (no service on set 1 = 24.-26.12):
    # on Christmas Eve the column says when the next departure is, then lists departures.
    import dataclasses
    variants = [dataclasses.replace(v, special_dates=[("1", "0")])
                for v in store.variants_for_pair("bus", "1", VANA_PAASKULA, KOSMOS)]
    now = TALLINN.localize(datetime(2026, 12, 24, 12, 0))
    rows = S.build_rows(variants, store.special_dates(), now, 4)
    assert rows[0].kind == S.TRIP and rows[0].past  # last trip of 23.12
    assert rows[1].kind == S.MESSAGE and rows[1].until.date() == date(2026, 12, 27)
    assert [r.kind for r in rows[2:]] == [S.TRIP, S.TRIP]  # no separator right after the message
    assert all(r.departure.dep.date() == date(2026, 12, 27) for r in rows[2:])


def test_previous_service_day_shows_after_midnight(store):
    rows = _rows(store, "bus", "1", VANA_PAASKULA, KOSMOS, datetime(2026, 12, 3, 0, 5), count=2)
    assert rows[0].past and rows[0].departure.dep == TALLINN.localize(datetime(2026, 12, 2, 23, 38))
    assert _trips(rows)[1] == ("05:25", "05:47", False)


def test_holiday_uses_sunday_timetable(store):
    def day(d):
        rows = _rows(store, "bus", "1", VANA_PAASKULA, KOSMOS, datetime.combine(d, datetime.min.time()), count=200)
        return [_trips([r])[0] for r in rows if r.kind == S.TRIP and not r.past and r.departure.dep.date() == d]
    christmas_eve, sunday, thursday = day(date(2026, 12, 24)), day(date(2026, 12, 6)), day(date(2026, 12, 3))
    assert christmas_eve == sunday != thursday


def test_no_departures_at_all(store):
    rows = S.build_rows([], store.special_dates(), TALLINN.localize(datetime(2026, 12, 2, 12, 0)), 5)
    assert len(rows) == 1 and rows[0].kind == S.MESSAGE and rows[0].until is None


@pytest.mark.parametrize("tz", [TALLINN, ZoneInfo("Europe/Tallinn")])
def test_dst_change_days_keep_wall_clock_times(store, tz):
    # 2027-03-28: clocks jump 03:00 -> 04:00; 2026-10-25 style fall back is covered by localize()
    rows = _rows(store, "bus", "1", VANA_PAASKULA, KOSMOS, datetime(2027, 3, 28, 5, 0), count=3, tz=tz)
    deps = [r.departure.dep for r in rows if r.kind == S.TRIP and not r.past]
    assert deps and all(d.utcoffset() == timedelta(hours=3) for d in deps)
    assert deps == sorted(deps)


def test_split_columns():
    assert S.split_columns(list(range(7)), 3, 3) == [[0, 1, 2], [3, 4, 5], [6]]


# --------------------------------------------------------------------- rendering (step 7)
from PIL import Image  # noqa: E402

from plugins.tallinn_transport import ttp_icons, ttp_render as R  # noqa: E402
from plugins.tallinn_transport.i18n import ScreenText  # noqa: E402

NOW = TALLINN.localize(datetime(2026, 12, 2, 20, 45))


def _panel(store, transport, num, direction, i, k):
    stops = store.stops(transport, num, direction)
    a, b = stops[i], stops[k]
    panel = R.Panel(transport, num, store.route_name(transport, num, direction), a["name"], b["name"])
    return panel, store.variants_for_pair(transport, num, a["id"], b["id"])


class RowsSpy:
    def __init__(self, store, variants):
        self.store, self.variants, self.calls = store, variants, []

    def __call__(self, index, count):
        self.calls.append((index, count))
        return S.build_rows(self.variants[index], self.store.special_dates(), NOW, count)


def _render(store, specs, size=(800, 480), language="en", scale=1.0, settings=None, warning=None):
    panels, variants = zip(*[_panel(store, *spec) for spec in specs])
    spy = RowsSpy(store, variants)
    renderer = R.TimetableRenderer(size, settings or {}, ScreenText(language), NOW, scale)
    image, per_column = renderer.render(list(panels), spy, warning)
    return image, per_column, spy


BUS1 = ("bus", "1", "a-b", 0, 12)
T1 = ("tram", "T1", "b-a", 2, 8)
BUS9 = ("bus", "9", "a-b", 0, 6)


def _ink_bbox(image):
    return Image.eval(image.convert("L"), lambda v: 255 - v).getbbox()


@pytest.mark.parametrize("specs", [[BUS1], [BUS1, T1], [BUS1, T1, BUS9]])
@pytest.mark.parametrize("language", ["en", "et"])
def test_render_layouts(store, specs, language):
    image, per_column, spy = _render(store, specs, language=language)
    assert image.size == (800, 480)
    assert per_column >= 8
    if len(specs) == 1:
        assert spy.calls == [(0, per_column * 3)]  # one list continued over 3 columns
    else:
        assert spy.calls == [(i, per_column) for i in range(len(specs))]
    x0, y0, x1, y1 = _ink_bbox(image)
    assert x0 < 40 and y0 < 40 and x1 > 760 and y1 > 440  # content spans the screen


def test_render_portrait_and_font_scales(store):
    image, per_column, _ = _render(store, [BUS1, T1], size=(480, 800))
    assert image.size == (480, 800) and per_column > 10
    small = _render(store, [BUS1, T1, BUS9], scale=0.7)[1]
    large = _render(store, [BUS1, T1, BUS9], scale=1.3)[1]
    assert small > large >= 4


def test_render_error_panel_skips_schedule(store):
    panels = [_panel(store, *BUS1)[0], R.Panel("tram", "T1", "", "", "", error="Stop not found")]
    variants = [store.variants_for_pair("bus", "1", VANA_PAASKULA, KOSMOS), []]
    spy = RowsSpy(store, variants)
    renderer = R.TimetableRenderer((800, 480), {}, ScreenText("en"), NOW)
    renderer.render(panels, spy)
    assert [c[0] for c in spy.calls] == [0]


def test_render_single_error_panel(store):
    renderer = R.TimetableRenderer((800, 480), {}, ScreenText("en"), NOW)
    image, _ = renderer.render([R.Panel("bus", "1", "", "", "", error="Choose a route")],
                               lambda i, n: pytest.fail("no schedule for an error panel"))
    assert image.size == (800, 480)


def test_render_honours_text_and_background_color(store):
    image, _, _ = _render(store, [BUS1], settings={"backgroundOption": "color", "backgroundColor": "#000000",
                                                   "textColor": "#ffffff"})
    colors = dict((c, n) for n, c in image.getcolors(1 << 20))
    assert colors.get((0, 0, 0), 0) > colors.get((255, 255, 255), 0) > 1000


def test_stop_line_keeps_short_destination_whole(store):
    # regression: "Viru" was truncated to "V…" next to a long departure stop name
    renderer = R.TimetableRenderer((800, 480), {}, ScreenText("en"), NOW)
    drawn = []
    original = renderer.draw.text
    renderer.draw.text = lambda xy, text, **kw: (drawn.append(text), original(xy, text, **kw))
    renderer.draw_stops(R.Panel("bus", "91", "", "Balti jaam 6 (train station)", "Viru"), 0, 0, 240)
    assert drawn[1] == "Viru" and drawn[0].endswith("…")


def test_time_text_uses_tabular_digits(store):
    renderer = R.TimetableRenderer((800, 480), {}, ScreenText("en"), NOW)
    xs = []
    original = renderer.draw.text
    renderer.draw.text = lambda xy, text, **kw: (xs.append(xy[0]), original(xy, text, **kw))
    renderer.time_text(0, 20, datetime(2026, 1, 1, 11, 11), renderer.time_font)
    renderer.time_text(0, 20, datetime(2026, 1, 1, 0, 0), renderer.time_font)
    assert xs[:5] == xs[5:]  # '1' and '0' get the same cells


@pytest.mark.parametrize("transport", ["bus", "trol", "tram", "unknown"])
def test_icons(transport):
    mask = ttp_icons.icon_mask(transport, 40)
    assert mask.size == (40, 40) and mask.mode == "L"
    assert 0.2 < sum(mask.histogram()[129:]) / 1600 < 0.8


def test_icons_differ():
    masks = [ttp_icons.icon_mask(t, 64).tobytes() for t in ("bus", "trol", "tram")]
    assert len(set(masks)) == 3


def test_plugin_icon_file(tmp_path):
    path = tmp_path / "icon.png"
    ttp_icons.build_plugin_icon(str(path))
    icon = Image.open(path)
    assert icon.size == (512, 512) and icon.mode == "RGBA"
    shipped = Image.open(os.path.join(os.path.dirname(__file__), "..", "src", "plugins", "tallinn_transport", "icon.png"))
    assert shipped.size == (512, 512)


@pytest.mark.parametrize("language, expected", [
    ("en", ["Tomorrow", "Saturday 5.12.", "No departures until Saturday 00:30", "No departures until tomorrow 05:00"]),
    ("et", ["Homme", "Laupäev 5.12.", "Väljumisi pole kuni laupäev 00:30", "Väljumisi pole kuni homme 05:00"]),
    ("xx", ["Tomorrow", "Saturday 5.12.", "No departures until Saturday 00:30", "No departures until tomorrow 05:00"]),
])
def test_screen_text(language, expected):
    t = ScreenText(language)
    today = date(2026, 12, 2)
    assert [t.separator(date(2026, 12, 3), today), t.separator(date(2026, 12, 5), today),
            t.until(datetime(2026, 12, 5, 0, 30), today), t.until(datetime(2026, 12, 3, 5, 0), today)] == expected


# --------------------------------------------------------------------- generate_image (step 8)
from plugins.tallinn_transport import tallinn_transport as TT  # noqa: E402


class DeviceConfig:
    def __init__(self, resolution=(800, 480), orientation="horizontal"):
        self.resolution, self.orientation = resolution, orientation

    def get_resolution(self):
        return self.resolution

    def get_config(self, key, default=None):
        return {"orientation": self.orientation, "timezone": "America/New_York"}.get(key, default)


def _settings(*routes, **extra):
    s = {f: [] for f in TT.ROUTE_FIELDS}
    for route in routes:
        for field, value in zip(TT.ROUTE_FIELDS, route):
            s[field].append(value)
    s.update(extra)
    return s


ROUTE_1 = ("bus", "1", "a-b", VANA_PAASKULA, KOSMOS)


@pytest.fixture
def ready_plugin(plugin, monkeypatch):
    plugin.handle_api("refresh", {}, "POST")
    monkeypatch.setattr(plugin, "now", lambda: NOW)
    return plugin


def test_route_configs_parsing():
    s = _settings(ROUTE_1, ("bus", "", "", "", ""), ("tram", "T1", "b-a", "x", ""))
    assert TT.route_configs(s) == [ROUTE_1, ("tram", "T1", "b-a", "x", "")]  # empty 2nd block dropped
    assert TT.route_configs({"transport[]": "bus", "route[]": "1"}) == [("bus", "1", "", "", "")]
    assert TT.route_configs({}) == []
    many = _settings(*[ROUTE_1] * 5)
    assert len(TT.route_configs(many)) == TT.MAX_ROUTES


def test_generate_image_end_to_end(ready_plugin):
    image = ready_plugin.generate_image(_settings(ROUTE_1, ("tram", "T1", "b-a", "10703-1", "10801-1")),
                                        DeviceConfig())
    assert image.size == (800, 480)
    image = ready_plugin.generate_image(_settings(ROUTE_1, fontSize="x-large", language="et"),
                                        DeviceConfig(orientation="vertical"))
    assert image.size == (480, 800)


def test_generate_image_downloads_data_first(plugin, monkeypatch):
    monkeypatch.setattr(plugin, "now", lambda: NOW)
    assert plugin.generate_image(_settings(ROUTE_1), DeviceConfig()).size == (800, 480)
    assert len(plugin._session.calls) == 2


def test_generate_image_requires_a_route(ready_plugin):
    with pytest.raises(RuntimeError, match="Choose at least one route"):
        ready_plugin.generate_image(_settings(("bus", "", "", "", "")), DeviceConfig())


def test_generate_image_without_data_raises(plugin):
    plugin._session.responses = {"routes.txt": 503}
    with pytest.raises(RuntimeError, match="HTTP 503"):
        plugin.generate_image(_settings(ROUTE_1), DeviceConfig())


def test_stale_config_renders_error_panel(ready_plugin):
    stale = ("bus", "1", "a-b", "gone-1", KOSMOS)
    panel, variants = ready_plugin._panel(ready_plugin.data.store, stale, ScreenText("en"))
    assert panel.error and not variants
    reversed_pair = ("bus", "1", "a-b", KOSMOS, VANA_PAASKULA)
    assert ready_plugin._panel(ready_plugin.data.store, reversed_pair, ScreenText("en"))[0].error
    incomplete = ("tram", "T1", "", "", "")
    assert ready_plugin._panel(ready_plugin.data.store, incomplete, ScreenText("et"))[0].error == "Vali seadetes liin"
    # one bad route among good ones still renders; all bad fails loudly
    assert ready_plugin.generate_image(_settings(ROUTE_1, stale), DeviceConfig()).size == (800, 480)
    with pytest.raises(RuntimeError):
        ready_plugin.generate_image(_settings(stale, incomplete), DeviceConfig())


def test_footer_warning():
    text = ScreenText("en")
    fresh = {"stale": False, "valid_until": None, "last_check": NOW.timestamp()}
    assert TT.footer_warning(fresh, NOW, text) is None
    stale = dict(fresh, stale=True, last_check=TALLINN.localize(datetime(2026, 11, 28, 9, 0)).timestamp())
    assert TT.footer_warning(stale, NOW, text) == "Timetables not updated since 28.11."
    expired = dict(fresh, valid_until=P.day_number(date(2026, 11, 30)))
    assert TT.footer_warning(expired, NOW, text) == "Timetable data expired 30.11."
    assert TT.footer_warning(dict(fresh, valid_until=P.day_number(date(2027, 1, 1))), NOW, text) is None


def test_schedule_uses_tallinn_time_not_device_timezone(ready_plugin, monkeypatch):
    seen = []
    original = S.build_rows
    monkeypatch.setattr(S, "build_rows", lambda v, sd, now, count: (seen.append(now), original(v, sd, now, count))[1])
    monkeypatch.setattr(ready_plugin, "now", TT.TallinnTransport.now.__get__(ready_plugin))  # real clock
    ready_plugin.generate_image(_settings(ROUTE_1), DeviceConfig())  # device says America/New_York
    assert seen and all(n.tzinfo.zone == "Europe/Tallinn" for n in seen)


def test_special_dates_filtered_query(store):
    everything = store.special_dates()
    variants = store.variants_for_pair("bus", "1", VANA_PAASKULA, KOSMOS)
    needed = S.required_special_dates(variants)
    assert needed == {"1"}  # holiday set; route 1 references set 1 too
    assert store.special_dates(needed) == {"1": everything["1"]}
    assert store.special_dates([]) == {}
    rows_all = S.build_rows(variants, everything, NOW, 10)
    rows_needed = S.build_rows(variants, store.special_dates(needed), NOW, 10)
    assert _trips(rows_all) == _trips(rows_needed)
