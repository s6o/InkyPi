"""Panel power handling that keeps a Pi Zero from browning out when the e-paper panel powers up."""

import sys
import types

import pytest
from PIL import Image

import display.waveshare_display as wd


class FakeImplementation:
    keep_panel_power = False


class FakeEPD:
    width, height = 800, 480

    def __init__(self):
        self.calls = []

    def init(self):
        self.calls.append("init")

    def getbuffer(self, image):
        return image

    def display(self, buffer):
        self.calls.append("display")

    def sleep(self):
        self.calls.append("sleep")


class FakeConfig:
    def __init__(self, **config):
        self.config = {"display_type": "fake_epd", "resolution": [800, 480], **config}

    def get_config(self, key, default=None):
        return self.config.get(key, default)

    def update_value(self, key, value, write=False):
        self.config[key] = value


@pytest.fixture
def fake_driver(monkeypatch):
    implementation = FakeImplementation()
    module = types.ModuleType("display.waveshare_epd.fake_epd")
    module.EPD = FakeEPD
    module.epdconfig = types.SimpleNamespace(implementation=implementation)
    monkeypatch.setitem(sys.modules, "display.waveshare_epd.fake_epd", module)
    sleeps = []
    monkeypatch.setattr(wd.time, "sleep", sleeps.append)
    return implementation, sleeps


def make_display(monkeypatch, armv6, uptime, **config):
    monkeypatch.setattr(wd, "_is_low_power_board", lambda: armv6)
    monkeypatch.setattr(wd, "_uptime_seconds", lambda: uptime)
    return wd.WaveshareDisplay(FakeConfig(**config))


def test_pi_zero_defers_power_up_and_keeps_panel_powered(monkeypatch, fake_driver):
    implementation, sleeps = fake_driver
    display = make_display(monkeypatch, armv6=True, uptime=60)
    assert display.epd_display.calls == []          # not powered up at startup
    assert implementation.keep_panel_power is True

    display.display_image(Image.new("1", (800, 480)))
    assert sleeps == [120]                          # waited until 180 s after boot
    assert display.epd_display.calls == ["init", "display", "sleep"]


def test_no_wait_once_boot_has_settled(monkeypatch, fake_driver):
    _, sleeps = fake_driver
    display = make_display(monkeypatch, armv6=True, uptime=600)
    display.display_image(Image.new("1", (800, 480)))
    assert sleeps == []


def test_other_boards_keep_upstream_behaviour(monkeypatch, fake_driver):
    implementation, sleeps = fake_driver
    display = make_display(monkeypatch, armv6=False, uptime=10)
    assert display.epd_display.calls == ["init"]    # powered up at startup as before
    assert implementation.keep_panel_power is False
    display.display_image(Image.new("1", (800, 480)))
    assert sleeps == []


def test_settings_override_defaults(monkeypatch, fake_driver):
    implementation, sleeps = fake_driver
    display = make_display(monkeypatch, armv6=True, uptime=10,
                           waveshare_keep_panel_power=False, waveshare_power_on_min_uptime=0)
    assert display.epd_display.calls == ["init"]
    assert implementation.keep_panel_power is False
