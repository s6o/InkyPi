"""Keeping the e-paper panel powered so a Pi Zero does not brown out at every refresh."""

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
def implementation(monkeypatch):
    implementation = FakeImplementation()
    module = types.ModuleType("display.waveshare_epd.fake_epd")
    module.EPD = FakeEPD
    module.epdconfig = types.SimpleNamespace(implementation=implementation)
    monkeypatch.setitem(sys.modules, "display.waveshare_epd.fake_epd", module)
    return implementation


def make_display(monkeypatch, armv6, **config):
    monkeypatch.setattr(wd, "_is_low_power_board", lambda: armv6)
    return wd.WaveshareDisplay(FakeConfig(**config))


def test_pi_zero_keeps_panel_powered(monkeypatch, implementation):
    display = make_display(monkeypatch, armv6=True)
    assert implementation.keep_panel_power is True
    assert display.epd_display.calls == ["init"]        # powered up at startup, as before
    display.display_image(Image.new("1", (800, 480)))
    assert display.epd_display.calls == ["init", "init", "display", "sleep"]


def test_other_boards_keep_upstream_behaviour(monkeypatch, implementation):
    make_display(monkeypatch, armv6=False)
    assert implementation.keep_panel_power is False


def test_setting_overrides_default(monkeypatch, implementation):
    make_display(monkeypatch, armv6=True, waveshare_keep_panel_power=False)
    assert implementation.keep_panel_power is False
