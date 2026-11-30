"""Web UI caching and plugin form prefill."""

import os
import shutil
import time
from email.utils import formatdate, parsedate_to_datetime
from unittest.mock import MagicMock

import pytest

import blueprints.main as main_module
from blueprints.main import main_bp
from blueprints.plugin import plugin_bp
from utils.web import InkyPiFlask


@pytest.fixture
def static_app(tmp_path):
    root = tmp_path / "src"
    (root / "static" / "images").mkdir(parents=True)
    (root / "static" / "styles").mkdir()
    (root / "static" / "images" / "current_image.png").write_bytes(b"png")
    (root / "static" / "styles" / "main.css").write_text("body{}")
    app = InkyPiFlask("inkypi_test", root_path=str(root))
    app.register_blueprint(main_bp)
    return app, root


def test_static_assets_cached_but_images_revalidated(static_app):
    app, _ = static_app
    client = app.test_client()
    css = client.get("/static/styles/main.css")
    assert "max-age=86400" in css.headers["Cache-Control"]
    img = client.get("/static/images/current_image.png")
    assert "max-age=86400" not in img.headers.get("Cache-Control", "")


def test_current_image_last_modified_is_gmt(static_app, monkeypatch):
    app, root = static_app
    image = root / "static" / "images" / "current_image.png"
    # the endpoint resolves the image relative to the blueprints package
    monkeypatch.setattr(main_module.os.path, "dirname", lambda p, _d=os.path.dirname: str(root / "x") if p.endswith("main.py") else _d(p))
    mtime = int(time.time()) - 120
    os.utime(image, (mtime, mtime))
    client = app.test_client()

    first = client.get("/api/current_image")
    assert first.status_code == 200
    last_modified = first.headers["Last-Modified"]
    assert last_modified == formatdate(mtime, usegmt=True)
    assert int(parsedate_to_datetime(last_modified).timestamp()) == mtime

    assert client.get("/api/current_image", headers={"If-Modified-Since": last_modified}).status_code == 304
    os.utime(image, (mtime + 60, mtime + 60))
    assert client.get("/api/current_image", headers={"If-Modified-Since": last_modified}).status_code == 200


class FakeConfig:
    def __init__(self, plugins):
        self.config = {}
        self.plugins = plugins
        self.writes = 0
        self.playlist_manager = MagicMock()
        self.playlist_manager.get_playlist_names.return_value = []

    def get_config(self, key=None, default={}):
        return self.config.get(key, default)

    def update_value(self, key, value, write=False):
        self.config[key] = value
        self.writes += write

    def get_plugin(self, plugin_id):
        return next((p for p in self.plugins if p["id"] == plugin_id), None)

    def get_playlist_manager(self):
        return self.playlist_manager


def test_update_now_settings_prefill_plugin_form(monkeypatch):
    src = os.path.join(os.path.dirname(__file__), "..", "src")
    app = InkyPiFlask("inkypi_test", root_path=os.path.abspath(src),
                      template_folder=os.path.abspath(os.path.join(src, "templates")))
    from jinja2 import ChoiceLoader, FileSystemLoader
    app.jinja_loader = ChoiceLoader([FileSystemLoader(os.path.join(src, "templates")),
                                     FileSystemLoader(os.path.join(src, "plugins"))])
    from blueprints.apikeys import apikeys_bp
    from blueprints.playlist import playlist_bp
    from blueprints.settings import settings_bp
    for bp in (plugin_bp, main_bp, playlist_bp, settings_bp, apikeys_bp):
        app.register_blueprint(bp)

    plugin_info = {"id": "countdown", "class": "Countdown", "display_name": "Countdown"}
    config = FakeConfig([plugin_info])
    refresh_task = MagicMock(running=True)
    app.config.update(DEVICE_CONFIG=config, REFRESH_TASK=refresh_task, DISPLAY_MANAGER=MagicMock())

    from plugins.countdown.countdown import Countdown
    from plugins import plugin_registry
    monkeypatch.setitem(plugin_registry.PLUGIN_CLASSES, "countdown", Countdown(plugin_info))

    client = app.test_client()
    page = client.get("/plugin/countdown").get_data(as_text=True)
    assert "const pluginSettings = {}" in page

    resp = client.post("/update_now", data={"plugin_id": "countdown", "title": "Summer", "date": "2027-06-20"})
    assert resp.status_code == 200
    assert config.config["last_plugin_settings"]["countdown"] == {"title": "Summer", "date": "2027-06-20"}
    assert config.writes == 1

    page = client.get("/plugin/countdown").get_data(as_text=True)
    assert '"title": "Summer"' in page
    assert "Object.keys(pluginSettings).length > 0" in page


def test_settings_kept_when_update_fails(monkeypatch):
    src = os.path.join(os.path.dirname(__file__), "..", "src")
    app = InkyPiFlask("inkypi_test", root_path=os.path.abspath(src))
    app.register_blueprint(plugin_bp)
    config = FakeConfig([{"id": "weather", "class": "Weather"}])
    refresh_task = MagicMock(running=True)
    refresh_task.manual_update.side_effect = RuntimeError("OpenMeteo request failure")
    app.config.update(DEVICE_CONFIG=config, REFRESH_TASK=refresh_task, DISPLAY_MANAGER=MagicMock())

    resp = app.test_client().post("/update_now", data={"plugin_id": "weather", "latitude": "60.1"})
    assert resp.status_code == 500
    assert config.config["last_plugin_settings"]["weather"] == {"latitude": "60.1"}


def test_plugin_images_are_cacheable():
    src = os.path.join(os.path.dirname(__file__), "..", "src")
    app = InkyPiFlask("inkypi_test", root_path=os.path.abspath(src))
    app.register_blueprint(plugin_bp)
    resp = app.test_client().get("/images/clock/icon.png")
    assert resp.status_code == 200
    assert "max-age=86400" in resp.headers["Cache-Control"]


def test_newspaper_locations_match_template_logic():
    from plugins.newspaper.newspaper import NEWSPAPER_LOCATIONS, SORTED_NEWSPAPERS
    # reference: what the old Jinja expression produced (case-insensitive unique/sort,
    # country of the first newspaper in the city)
    seen, cities = set(), []
    for n in SORTED_NEWSPAPERS:
        if n["city"].lower() not in seen:
            seen.add(n["city"].lower())
            cities.append(n["city"])
    cities.sort(key=str.lower)
    expected = [f"{c}, {next(n for n in SORTED_NEWSPAPERS if n['city'].lower() == c.lower())['country']}"
                for c in cities]
    assert NEWSPAPER_LOCATIONS == expected and len(expected) > 100


def test_template_bytecode_cache(tmp_path):
    from utils.web import enable_template_bytecode_cache
    app = InkyPiFlask("inkypi_test", root_path=str(tmp_path))
    (tmp_path / "templates").mkdir()
    (tmp_path / "templates" / "page.html").write_text("Hello {{ name }}")
    enable_template_bytecode_cache(app, str(tmp_path / "cache"))
    with app.app_context():
        from flask import render_template
        assert render_template("page.html", name="Pi") == "Hello Pi"
    assert any((tmp_path / "cache").iterdir())


def test_static_urls_carry_file_mtime(static_app):
    app, root = static_app
    css = root / "static" / "styles" / "main.css"
    os.utime(css, (1_700_000_000, 1_700_000_000))
    with app.test_request_context():
        from flask import url_for
        assert url_for("static", filename="styles/main.css") == "/static/styles/main.css?v=1700000000"
        # a missing file still gets a plain URL
        assert url_for("static", filename="styles/missing.css") == "/static/styles/missing.css"
    assert app.test_client().get("/static/styles/main.css?v=1700000000").status_code == 200
