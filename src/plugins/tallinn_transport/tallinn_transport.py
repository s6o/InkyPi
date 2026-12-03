"""Tallinn public transport timetables (transport.tallinn.ee) for 1-3 configured routes.

See README.md for the requirements and PLAN.md for the design.
"""

import logging
import time
from datetime import datetime

import pytz

from plugins.base_plugin.base_plugin import BasePlugin
from plugins.calendar.constants import FONT_SIZES
from plugins.tallinn_transport import i18n, ttp_parse
from plugins.tallinn_transport.ttp_fetch import TTPData
from plugins.tallinn_transport.ttp_parse import TRANSPORT_TYPES

logger = logging.getLogger(__name__)

MAX_ROUTES = 3
MANUAL_REFRESH_INTERVAL = 60  # seconds between settings-page triggered downloads

# Same options and labels as the Calendar plugin's font size drop-down.
FONT_SIZE_LABELS = {
    "x-small": "Extra Small", "smaller": "Smaller", "small": "Small", "normal": "Normal",
    "large": "Large", "larger": "Larger", "x-large": "Extra Large",
}


class TallinnTransport(BasePlugin):
    def __init__(self, config, **dependencies):
        super().__init__(config, **dependencies)
        self._data = None

    @property
    def data(self):
        if self._data is None:
            self._data = TTPData()
        return self._data

    # ------------------------------------------------------------- settings page
    def generate_settings_template(self):
        params = super().generate_settings_template()
        params["style_settings"] = True
        params["font_sizes"] = [(key, FONT_SIZE_LABELS.get(key, key)) for key in FONT_SIZES]
        params["languages"] = i18n.LANGUAGES
        params["ttp_i18n"] = {"settings": i18n.SETTINGS, "transport": i18n.TRANSPORT_LABELS}
        params["transport_types"] = list(TRANSPORT_TYPES)
        params["max_routes"] = MAX_ROUTES
        return params

    def handle_api(self, action, args, method):
        if action == "status" and method == "GET":
            return self.data.status()
        if action == "refresh" and method == "POST":
            return self._manual_refresh()
        if method != "GET" or action not in ("routes", "directions", "stops"):
            raise NotImplementedError(action)

        store = self.data.store
        if not store.is_ready():
            raise RuntimeError("Transport data has not been downloaded yet")
        transport = self._require(args, "transport")
        if transport not in TRANSPORT_TYPES:
            raise ValueError(f"Unknown transport type '{transport}'")
        if action == "routes":
            return store.routes(transport)
        num = self._require(args, "route")
        if action == "directions":
            return store.directions(transport, num)
        return store.stops(transport, num, self._require(args, "direction"))

    def _manual_refresh(self):
        """Download or re-check the data from the settings page, at most once a minute."""
        status = self.data.status()
        last_attempt = self.data.load_state().get("last_attempt", 0)
        if status["ready"] and time.time() - last_attempt < MANUAL_REFRESH_INTERVAL:
            return status
        return self.data.ensure_data(force=True)

    @staticmethod
    def _require(args, name):
        value = (args.get(name) or "").strip()
        if not value:
            raise ValueError(f"Missing parameter '{name}'")
        return value

    # ------------------------------------------------------------- screen
    def generate_image(self, settings, device_config):
        from plugins.tallinn_transport import ttp_schedule
        from plugins.tallinn_transport.ttp_render import render_timetables

        configs = route_configs(settings)
        if not configs:
            raise RuntimeError("Choose at least one route in the Tallinn Transport settings")

        status = self.data.ensure_data()  # daily check; raises only if no data exists at all
        store = self.data.store
        text = i18n.ScreenText(settings.get("language"))
        now = self.now()

        panels, variants = [], []
        for cfg in configs:
            panel, found = self._panel(store, cfg, text)
            panels.append(panel)
            variants.append(found)
        if all(p.error for p in panels) and len(panels) > 1:
            raise RuntimeError("; ".join(p.error for p in panels))

        special_dates = store.special_dates(
            ttp_schedule.required_special_dates(v for found in variants for v in found))

        def rows_for(index, count):
            return ttp_schedule.build_rows(variants[index], special_dates, now, count)

        dimensions = device_config.get_resolution()
        if device_config.get_config("orientation") == "vertical":
            dimensions = dimensions[::-1]
        font_scale = FONT_SIZES.get(settings.get("fontSize") or "normal", 1)
        warning = footer_warning(status, now, text)
        return render_timetables(dimensions, settings, panels, rows_for, now, text, font_scale, warning)

    def now(self):
        return datetime.now(tallinn())

    def _panel(self, store, cfg, text):
        """Header data and serving variants of one configured route, or an error panel."""
        from plugins.tallinn_transport.ttp_render import Panel

        transport, num, direction, from_stop, to_stop = cfg
        if not all(cfg):
            return Panel(transport or "bus", num or "?", "", "", "", error=text.get("not_configured")), []
        name = store.route_name(transport, num, direction)
        names = store.stop_names([from_stop, to_stop])
        if name is None or from_stop not in names or to_stop not in names:
            return Panel(transport, num, name or "", "", "", error=text.get("reconfigure")), []
        found = store.variants_for_pair(transport, num, from_stop, to_stop)
        panel = Panel(transport, num, name, names[from_stop], names[to_stop])
        if not found:
            panel.error = text.get("reconfigure")
        return panel, found


def tallinn():
    """TTP timetables are Tallinn wall-clock times. Created lazily: building the pytz
    zone at import costs ~0.45 s of InkyPi start-up on a Pi Zero."""
    return pytz.timezone("Europe/Tallinn")  # pytz caches the zone after the first call
ROUTE_FIELDS = ("transport[]", "route[]", "direction[]", "fromStop[]", "toStop[]")


def route_configs(settings):
    """[(transport, num, direction, from_stop, to_stop)] of the 1-3 configured route blocks.

    Blocks left completely empty are dropped; partially filled ones are kept (they
    render as 'choose a route' panels)."""
    columns = []
    for field in ROUTE_FIELDS:
        value = settings.get(field)
        values = value if isinstance(value, list) else ([value] if value else [])
        columns.append([str(v or "").strip() for v in values])
    count = max((len(c) for c in columns), default=0)
    configs = []
    for i in range(count):
        cfg = tuple(c[i] if i < len(c) else "" for c in columns)
        if cfg[1] or cfg[3] or cfg[4]:  # a block with only the default transport is empty
            configs.append(cfg)
    return configs[:MAX_ROUTES]


def footer_warning(status, now, text):
    """'Timetables not updated since …' / 'Timetable data expired …', or None (D8)."""
    valid_until = status.get("valid_until")
    if valid_until and ttp_parse.day_number(now.date()) > valid_until:
        return text.get("expired", date=text.short_date(ttp_parse.from_day_number(valid_until)))
    if status.get("stale"):
        last = status.get("last_check")
        return text.get("stale", date=text.short_date(datetime.fromtimestamp(last or 0, tallinn()).date()))
    return None
