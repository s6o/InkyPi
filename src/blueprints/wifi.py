"""WiFi section of the Settings page: list, add, forget and switch saved networks."""

import logging
import socket

from flask import Blueprint, jsonify, request

from utils import wifi

logger = logging.getLogger(__name__)
wifi_bp = Blueprint("wifi", __name__)


def _error(e, status=400):
    return jsonify({"error": str(e)}), status


@wifi_bp.route("/wifi/networks")
def networks():
    if not wifi.available():
        return jsonify({"available": False, "saved": [], "visible": [],
                        "hostname": socket.gethostname()})
    try:
        saved = wifi.saved_networks()
        visible = wifi.visible_networks() if request.args.get("scan") == "1" else []
    except wifi.WifiError as e:
        return _error(e, 500)
    return jsonify({
        "available": True,
        "hostname": socket.gethostname(),
        "saved": saved,
        "visible": visible,
        "switch": wifi.switch_status(),
    })


@wifi_bp.route("/wifi/add", methods=["POST"])
def add():
    data = request.get_json(silent=True) or {}
    try:
        message = wifi.add_network(data.get("ssid"), data.get("password"), bool(data.get("hidden")))
    except wifi.WifiError as e:
        return _error(e)
    return jsonify({"success": True, "message": message})


@wifi_bp.route("/wifi/forget", methods=["POST"])
def forget():
    data = request.get_json(silent=True) or {}
    try:
        message = wifi.forget_network(data.get("uuid"))
    except wifi.WifiError as e:
        return _error(e)
    return jsonify({"success": True, "message": message})


@wifi_bp.route("/wifi/connect", methods=["POST"])
def connect():
    data = request.get_json(silent=True) or {}
    try:
        ssid = wifi.start_switch(data.get("uuid"))
    except wifi.WifiError as e:
        return _error(e)
    host = socket.gethostname()
    return jsonify({
        "success": True,
        "message": (f"Switching to '{ssid}'. This page will lose its connection. "
                    f"Join '{ssid}' and open http://{host}.local. If the frame can't connect, "
                    f"it goes back to the current network within about a minute."),
    })
