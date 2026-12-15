"""Refresh loop outside playlist hours: the image on screen is re-rendered once a new day starts."""

from datetime import datetime
from unittest.mock import MagicMock

import pytest
import pytz

from model import PlaylistManager, RefreshInfo
from refresh_task import PlaylistRefresh, RefreshTask

TZ = pytz.timezone("Europe/Tallinn")


def plugin(plugin_id, name):
    return {"plugin_id": plugin_id, "name": name, "plugin_settings": {}, "refresh": {"interval": 3600}}


@pytest.fixture
def manager():
    return PlaylistManager.from_dict({"playlists": [
        {"name": "Default", "start_time": "07:30", "end_time": "21:30", "current_plugin_index": 1,
         "plugins": [plugin("weather", "Tallinn"), plugin("calendar", "Kalender")]}]})


def shown(refresh_time, refresh_type="Playlist"):
    return RefreshInfo(refresh_type, "calendar", refresh_time.isoformat(), "h",
                       playlist="Default", plugin_instance="Kalender")


def next_action(manager, latest, now):
    """What the loop decides at `now`, the way _run does it."""
    device_config = MagicMock()
    device_config.get_config.side_effect = lambda key, default=None: 300 if key == "plugin_cycle_interval_seconds" else default
    task = RefreshTask(device_config, MagicMock())
    playlist, plugin_instance = task._determine_next_plugin(manager, latest, now)
    if plugin_instance:
        return PlaylistRefresh(playlist, plugin_instance)
    if manager.active_playlist is None:
        return task._new_day_refresh(manager, latest, now)
    return None


EVENING = TZ.localize(datetime(2026, 12, 14, 21, 25))


def test_same_evening_keeps_the_image(manager):
    assert next_action(manager, shown(EVENING), TZ.localize(datetime(2026, 12, 14, 23, 55))) is None


def test_after_midnight_rerenders_the_plugin_on_screen_once(manager):
    action = next_action(manager, shown(EVENING), TZ.localize(datetime(2026, 12, 15, 0, 0, 12)))
    assert isinstance(action, PlaylistRefresh)
    assert action.plugin_instance is manager.get_playlist("Default").plugins[1]
    assert action.force and not action.move_cycle

    # once re-rendered, the refresh time is today and nothing more happens until the playlist starts
    assert next_action(manager, shown(TZ.localize(datetime(2026, 12, 15, 0, 0, 12))),
                       TZ.localize(datetime(2026, 12, 15, 5, 0))) is None


def test_compares_days_in_the_device_time_zone(manager):
    # 23:30 UTC on the 14th is already 01:30 on the 15th in Tallinn
    latest = shown(pytz.UTC.localize(datetime(2026, 12, 14, 23, 30)))
    assert next_action(manager, latest, TZ.localize(datetime(2026, 12, 15, 3, 0))) is None


def test_leaves_manual_updates_and_removed_plugins_alone(manager):
    now = TZ.localize(datetime(2026, 12, 15, 1, 0))
    assert next_action(manager, shown(EVENING, refresh_type="Manual Update"), now) is None
    manager.get_playlist("Default").delete_plugin("calendar", "Kalender")
    assert next_action(manager, shown(EVENING), now) is None


def test_inside_playlist_hours_the_cycle_is_unchanged(manager):
    action = next_action(manager, shown(EVENING), TZ.localize(datetime(2026, 12, 15, 7, 30)))
    assert action.plugin_instance.name == "Tallinn" and not action.force
