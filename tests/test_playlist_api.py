"""Remote-control API: list the active playlist and jump to one of its plugins."""

import json
import os
import threading
from datetime import datetime
from unittest.mock import MagicMock

import pytest
import pytz
from PIL import Image

from blueprints.playlist import playlist_bp
from model import PlaylistManager, RefreshInfo
from refresh_task import PlaylistRefresh, RefreshTask
from utils.web import InkyPiFlask

NOW = datetime(2026, 12, 1, 10, 0, tzinfo=pytz.UTC)


def plugin(plugin_id, name):
    return {"plugin_id": plugin_id, "name": name, "plugin_settings": {}, "refresh": {"interval": 3600}}


class FakeConfig:
    def __init__(self, playlist_manager, refresh_info=None):
        self.playlist_manager = playlist_manager
        self.refresh_info = refresh_info
        self.plugins = {"weather": {"display_name": "Weather"}, "clock": {"display_name": "Clock"}}

    def get_playlist_manager(self):
        return self.playlist_manager

    def get_refresh_info(self):
        return self.refresh_info

    def get_plugin(self, plugin_id):
        return self.plugins.get(plugin_id)


@pytest.fixture
def api():
    manager = PlaylistManager.from_dict({"playlists": [
        {"name": "Default", "start_time": "00:00", "end_time": "24:00", "current_plugin_index": 0,
         "plugins": [plugin("weather", "Tallinn"), plugin("clock", "Clock"), plugin("weather", "Tartu")]},
        {"name": "Night", "start_time": "22:00", "end_time": "06:00",
         "plugins": [plugin("clock", "Clock")]},
    ]})
    refresh_info = RefreshInfo("Playlist", "clock", NOW.isoformat(), "h", playlist="Default", plugin_instance="Clock")
    config = FakeConfig(manager, refresh_info)
    refresh_task = MagicMock()
    refresh_task.get_current_datetime.return_value = NOW
    refresh_task.request_update.return_value = True

    src = os.path.join(os.path.dirname(__file__), "..", "src")
    app = InkyPiFlask("inkypi_test", root_path=os.path.abspath(src))
    app.register_blueprint(playlist_bp)
    app.config.update(DEVICE_CONFIG=config, REFRESH_TASK=refresh_task)
    return app.test_client(), manager, refresh_task


def test_lists_active_playlist_with_current_plugin_marked(api):
    client, _, _ = api
    data = client.get("/api/playlists/active").get_json()
    assert data["playlist"] == "Default"
    assert [p["title"] for p in data["plugins"]] == ["Weather · Tallinn", "▶ Clock", "Weather · Tartu"]
    assert [p["index"] for p in data["plugins"]] == [0, 1, 2]
    assert data["plugins"][1]["showing"] is True
    assert data["titles"] == ["Weather · Tallinn", "▶ Clock", "Weather · Tartu"]


@pytest.mark.parametrize("title,name", [("Weather · Tartu", "Tartu"), ("▶ Clock", "Clock"), ("▶Clock", "Clock")])
def test_jump_by_chosen_title(api, title, name):
    client, _, refresh_task = api
    resp = client.post("/api/playlists/active/jump", json={"title": title})
    assert resp.status_code == 202
    assert refresh_task.request_update.call_args.args[0].plugin_instance.name == name


def test_picks_the_narrower_playlist_when_it_is_active(api):
    client, _, refresh_task = api
    refresh_task.get_current_datetime.return_value = NOW.replace(hour=23)
    data = client.get("/api/playlists/active").get_json()
    assert data["playlist"] == "Night"


def test_jump_queues_playlist_refresh_that_moves_cycle(api):
    client, manager, refresh_task = api
    item = client.get("/api/playlists/active").get_json()["plugins"][2]

    # an iOS Shortcut may send the chosen dictionary as-is, without a JSON content type
    resp = client.post("/api/playlists/active/jump", data=json.dumps(item))
    assert resp.status_code == 202
    action = refresh_task.request_update.call_args.args[0]
    assert isinstance(action, PlaylistRefresh)
    assert action.move_cycle and not action.force
    assert action.plugin_instance is manager.get_playlist("Default").plugins[2]


@pytest.mark.parametrize("body,status", [
    ({"index": 3}, 400),
    ({"index": "x"}, 400),
    ({"index": 1, "name": "Tartu"}, 409),
    ({"index": 1, "playlist": "Night"}, 409),
    ({"title": "Weather · Pärnu"}, 409),
    ({}, 400),
])
def test_jump_rejects_bad_or_stale_requests(api, body, status):
    client, _, refresh_task = api
    assert client.post("/api/playlists/active/jump", json=body).status_code == status
    refresh_task.request_update.assert_not_called()


def test_jump_reports_stopped_refresh_task(api):
    client, _, refresh_task = api
    refresh_task.request_update.return_value = False
    assert client.post("/api/playlists/active/jump", json={"index": 0}).status_code == 503


def test_move_cycle_makes_next_plugin_follow_the_jump(tmp_path):
    manager = PlaylistManager.from_dict({"playlists": [
        {"name": "Default", "start_time": "00:00", "end_time": "24:00", "current_plugin_index": 0,
         "plugins": [plugin("clock", "A"), plugin("clock", "B"), plugin("clock", "C")]}]})
    playlist = manager.get_playlist("Default")
    plugin_obj = MagicMock()
    plugin_obj.generate_image.return_value = Image.new("1", (4, 4))
    device_config = MagicMock(plugin_image_dir=str(tmp_path))

    PlaylistRefresh(playlist, playlist.plugins[1], move_cycle=True).execute(plugin_obj, device_config, NOW)
    assert playlist.get_next_plugin().name == "C"

    # without move_cycle (the web UI's "Display" button) the position is left alone
    PlaylistRefresh(playlist, playlist.plugins[0], force=True).execute(plugin_obj, device_config, NOW)
    assert playlist.get_next_plugin().name == "A"


def test_request_update_returns_immediately():
    task = RefreshTask(MagicMock(), MagicMock())
    started, release = threading.Event(), threading.Event()

    def slow_update(action):
        started.set()
        release.wait(5)

    task.manual_update = slow_update
    task.running = True
    assert task.request_update("action") is True
    assert started.wait(2)
    release.set()

    task.running = False
    assert task.request_update("action") is False


def test_outside_playlist_hours_says_when_playlists_run_and_logs_it(api, caplog):
    client, manager, refresh_task = api
    manager.playlists = [p for p in manager.playlists if p.name == "Night"]
    caplog.set_level("WARNING", logger="blueprints.playlist")

    for resp in (client.get("/api/playlists/active"), client.post("/api/playlists/active/jump", json={"index": 0})):
        assert resp.status_code == 404
        assert resp.get_json()["error"] == "No playlist is active right now (Night runs 22:00-06:00)"
    refresh_task.request_update.assert_not_called()
    assert [r.getMessage() for r in caplog.records] == [
        "Remote API request rejected. | GET /api/playlists/active | status: 404"
        " | error: No playlist is active right now (Night runs 22:00-06:00)",
        "Remote API request rejected. | POST /api/playlists/active/jump | status: 404"
        " | error: No playlist is active right now (Night runs 22:00-06:00)",
    ]
