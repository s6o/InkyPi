"""Plugin JSON API route: /plugin/<plugin_id>/api/<action> -> BasePlugin.handle_api."""

import os

import pytest

from blueprints.plugin import plugin_bp
from plugins import plugin_registry
from plugins.base_plugin.base_plugin import BasePlugin
from utils.web import InkyPiFlask


class EchoPlugin(BasePlugin):
    def handle_api(self, action, args, method):
        if action == "echo":
            return {"method": method, "args": args}
        if action == "bad":
            raise ValueError("bad parameter")
        if action == "busy":
            raise RuntimeError("not ready")
        if action == "boom":
            raise KeyError("boom")
        raise NotImplementedError(action)


class FakeConfig:
    plugins = {"echo": {"id": "echo", "class": "EchoPlugin"},
               "plain": {"id": "plain", "class": "BasePlugin"},
               "unloaded": {"id": "unloaded", "class": "Missing"}}

    def get_plugin(self, plugin_id):
        return self.plugins.get(plugin_id)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setitem(plugin_registry.PLUGIN_CLASSES, "echo", EchoPlugin(FakeConfig.plugins["echo"]))
    monkeypatch.setitem(plugin_registry.PLUGIN_CLASSES, "plain", BasePlugin(FakeConfig.plugins["plain"]))
    src = os.path.join(os.path.dirname(__file__), "..", "src")
    app = InkyPiFlask("inkypi_test", root_path=os.path.abspath(src))
    app.register_blueprint(plugin_bp)
    app.config.update(DEVICE_CONFIG=FakeConfig())
    return app.test_client()


def test_get_passes_query_args(client):
    response = client.get("/plugin/echo/api/echo?a=1&b=x")
    assert response.status_code == 200
    assert response.get_json() == {"method": "GET", "args": {"a": "1", "b": "x"}}


def test_post_merges_query_form_and_json(client):
    assert client.post("/plugin/echo/api/echo?a=1", data={"b": "2"}).get_json()["args"] == {"a": "1", "b": "2"}
    assert client.post("/plugin/echo/api/echo?a=1", json={"c": 3}).get_json()["args"] == {"a": "1", "c": 3}


@pytest.mark.parametrize("url, status", [
    ("/plugin/echo/api/unknown", 404),
    ("/plugin/plain/api/anything", 404),  # BasePlugin default
    ("/plugin/missing/api/echo", 404),
    ("/plugin/unloaded/api/echo", 404),
    ("/plugin/echo/api/bad", 400),
    ("/plugin/echo/api/busy", 503),
    ("/plugin/echo/api/boom", 500),
])
def test_errors_are_json(client, url, status):
    response = client.get(url)
    assert response.status_code == status
    assert response.get_json()["error"]


def test_other_methods_not_allowed(client):
    assert client.put("/plugin/echo/api/echo").status_code == 405
