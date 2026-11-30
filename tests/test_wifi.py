"""WiFi management (utils/wifi.py and the /wifi routes) against a fake nmcli."""

import subprocess
import threading

import pytest

import utils.wifi as wifi
from blueprints.wifi import wifi_bp
from utils.web import InkyPiFlask

HOME = "11111111-1111-1111-1111-111111111111"
PHONE = "22222222-2222-2222-2222-222222222222"


class FakeNmcli:
    """Records nmcli calls and answers the few commands utils.wifi uses."""

    def __init__(self):
        self.calls = []
        self.connections = {
            HOME: {"name": "Home", "ssid": "Home", "active": True},
            PHONE: {"name": "iPhone", "ssid": "Olli:s iPhone", "active": False},
        }
        self.fail_up = set()

    def __call__(self, cmd, capture_output, text, timeout):
        args = cmd[1:]
        self.calls.append(args)
        out, rc = "", 0
        if args[:4] == ["-t", "-f", "NAME,UUID,TYPE,ACTIVE,AUTOCONNECT", "connection"]:
            rows = [f"{c['name']}:{u}:802-11-wireless:{'yes' if c['active'] else 'no'}:yes"
                    for u, c in self.connections.items()]
            rows.append(f"eth0:33333333-3333-3333-3333-333333333333:802-3-ethernet:no:yes")
            out = "\n".join(rows) + "\n"
        elif args[:2] == ["-g", "802-11-wireless.ssid"]:
            out = self.connections[args[-1]]["ssid"] + "\n"
        elif "wifi" in args and "list" in args:
            out = "Home:70:WPA2\nOlli\\:s iPhone:40:WPA2 WPA3\n:90:WPA2\nHome:30:WPA2\nNew:55:WPA3\n"
        elif "up" in args:
            uuid = args[-1]
            if uuid in self.fail_up:
                return subprocess.CompletedProcess(cmd, 4, "", "Error: Connection activation failed: no network.\nHint: use 'journalctl -xe' to get more details.\n")
            for u, c in self.connections.items():
                c["active"] = u == uuid
        elif args[:2] == ["connection", "delete"]:
            del self.connections[args[-1]]
        return subprocess.CompletedProcess(cmd, rc, out, "")


@pytest.fixture
def nm(monkeypatch):
    fake = FakeNmcli()
    monkeypatch.setattr(wifi.shutil, "which", lambda name: "/usr/bin/nmcli")
    monkeypatch.setattr(wifi.subprocess, "run", fake)
    return fake


def run_switch(uuid):
    wifi.start_switch(uuid, delay=0)
    for t in threading.enumerate():
        if t.name == "wifi-switch":
            t.join(5)


def test_split_terse_unescapes_colons_and_backslashes():
    assert wifi.split_terse(r"a\:b:c\\d:") == ["a:b", "c\\d", ""]


def test_saved_networks_active_first_and_wifi_only(nm):
    saved = wifi.saved_networks()
    assert [n["uuid"] for n in saved] == [HOME, PHONE]
    assert saved[0]["active"] and saved[1]["ssid"] == "Olli:s iPhone"


def test_visible_networks_dedupes_and_skips_hidden(nm):
    visible = wifi.visible_networks()
    assert [n["ssid"] for n in visible] == ["Home", "New", "Olli:s iPhone"]
    assert visible[0]["signal"] == 70


@pytest.mark.parametrize("ssid,password", [("", "password1"), ("x" * 33, "password1"), ("Net", "short")])
def test_add_rejects_bad_input(nm, ssid, password):
    with pytest.raises(wifi.WifiError):
        wifi.add_network(ssid, password)


def test_add_new_network_picks_sae_for_wpa3_only(nm):
    wifi.add_network("New", "password1")
    add = nm.calls[-1]
    assert add[:2] == ["connection", "add"]
    assert add[add.index("wifi-sec.key-mgmt") + 1] == "sae"
    assert add[add.index("ssid") + 1] == "New"


def test_add_existing_ssid_modifies_instead_of_duplicating(nm):
    wifi.add_network("Home", "newpassword")
    assert nm.calls[-1][:4] == ["connection", "modify", "uuid", HOME]
    with pytest.raises(wifi.WifiError, match="already saved"):
        wifi.add_network("Home", "")


def test_forget_refuses_active_network(nm):
    with pytest.raises(wifi.WifiError, match="using"):
        wifi.forget_network(HOME)
    wifi.forget_network(PHONE)
    assert PHONE not in nm.connections


def test_bad_uuid_rejected_before_nmcli(nm):
    with pytest.raises(wifi.WifiError):
        wifi.start_switch("--help")
    assert nm.calls == []


def test_switch_connects(nm):
    run_switch(PHONE)
    assert nm.connections[PHONE]["active"]
    assert wifi.switch_status()["state"] == "connected"


def test_failed_switch_reconnects_previous(nm):
    nm.fail_up.add(PHONE)
    run_switch(PHONE)
    assert nm.connections[HOME]["active"]
    status = wifi.switch_status()
    assert status["state"] == "failed" and status["reverted_to"] == "Home"
    assert status["error"] == "Connection activation failed: no network."


def test_switch_to_active_network_is_an_error(nm):
    with pytest.raises(wifi.WifiError, match="already connected"):
        wifi.start_switch(HOME)


@pytest.fixture
def client(tmp_path):
    app = InkyPiFlask("inkypi_test", root_path=str(tmp_path))
    app.register_blueprint(wifi_bp)
    return app.test_client()


def test_routes_without_nmcli(client, monkeypatch):
    monkeypatch.setattr(wifi.shutil, "which", lambda name: None)
    assert client.get("/wifi/networks").get_json()["available"] is False
    response = client.post("/wifi/add", json={"ssid": "x", "password": "password1"})
    assert response.status_code == 400 and "nmcli" in response.get_json()["error"]


def test_routes_with_nmcli(client, nm):
    data = client.get("/wifi/networks?scan=1").get_json()
    assert data["available"] and len(data["saved"]) == 2 and data["visible"]
    assert client.post("/wifi/forget", json={"uuid": HOME}).status_code == 400
    assert client.post("/wifi/forget", json={"uuid": PHONE}).get_json()["success"]
