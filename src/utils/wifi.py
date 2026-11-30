"""Manage saved WiFi networks through NetworkManager's ``nmcli``.

The InkyPi service runs as root, so ``nmcli`` needs no sudo or polkit rule.
Connections are always addressed by UUID: names can repeat and contain any
character, UUIDs cannot.
"""

import logging
import re
import shutil
import subprocess
import threading
import time

logger = logging.getLogger(__name__)

WIFI_TYPE = "802-11-wireless"
NMCLI_TIMEOUT = 20          # seconds for ordinary nmcli calls
CONNECT_WAIT = 30           # seconds nmcli waits for a connection to come up
SWITCH_DELAY = 2.0          # lets the HTTP response reach the browser before the link drops

_UUID_RE = re.compile(r"^[0-9a-fA-F-]{36}$")
_switch_lock = threading.Lock()
_last_switch = {"state": "idle"}


class WifiError(Exception):
    """A user-facing error (bad input or a failed nmcli call)."""


def available():
    return shutil.which("nmcli") is not None


def split_terse(line):
    """Split one line of ``nmcli -t`` output, where ``:`` and ``\\`` are backslash-escaped."""
    fields, current, escaped = [], [], False
    for ch in line:
        if escaped:
            current.append(ch)
            escaped = False
        elif ch == "\\":
            escaped = True
        elif ch == ":":
            fields.append("".join(current))
            current = []
        else:
            current.append(ch)
    fields.append("".join(current))
    return fields


def _run(args, timeout=NMCLI_TIMEOUT):
    if not available():
        raise WifiError("NetworkManager (nmcli) is not available on this device.")
    try:
        result = subprocess.run(["nmcli", *args], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise WifiError(f"nmcli {args[0]} timed out.")
    if result.returncode != 0:
        lines = [l.strip() for l in (result.stderr or result.stdout).splitlines() if l.strip()]
        errors = [l.removeprefix("Error: ") for l in lines if l.startswith("Error")]
        raise WifiError((errors or lines or [f"nmcli failed ({result.returncode})."])[-1])
    return result.stdout


def _terse(args, timeout=NMCLI_TIMEOUT):
    return [split_terse(line) for line in _run(["-t", *args], timeout).splitlines() if line]


def _check_uuid(uuid):
    if not uuid or not _UUID_RE.match(uuid):
        raise WifiError("Invalid network id.")
    return uuid


def saved_networks():
    """Saved WiFi connections, active one first."""
    networks = []
    for name, uuid, ctype, active, autoconnect in _terse(
            ["-f", "NAME,UUID,TYPE,ACTIVE,AUTOCONNECT", "connection", "show"]):
        if ctype != WIFI_TYPE:
            continue
        ssid = _run(["-g", f"{WIFI_TYPE}.ssid", "connection", "show", "uuid", uuid]).strip()
        networks.append({
            "uuid": uuid,
            "name": name,
            "ssid": ssid or name,
            "active": active == "yes",
            "autoconnect": autoconnect == "yes",
        })
    networks.sort(key=lambda n: (not n["active"], n["ssid"].lower()))
    return networks


def visible_networks():
    """Networks in range, strongest first, one entry per SSID (hidden ones skipped)."""
    best = {}
    for ssid, signal, security in _terse(
            ["-f", "SSID,SIGNAL,SECURITY", "device", "wifi", "list", "--rescan", "auto"]):
        if not ssid:
            continue
        signal = int(signal) if signal.isdigit() else 0
        if ssid not in best or signal > best[ssid]["signal"]:
            best[ssid] = {"ssid": ssid, "signal": signal, "security": security.strip()}
    return sorted(best.values(), key=lambda n: -n["signal"])


def _find_saved(ssid):
    return next((n for n in saved_networks() if n["ssid"] == ssid), None)


def _key_mgmt(security):
    """Pick the key management for a network from its scan security string."""
    if "WPA3" in security and "WPA2" not in security and "WPA1" not in security:
        return "sae"
    return "wpa-psk"


def add_network(ssid, password, hidden=False):
    """Save a network (or update the password of an already saved SSID). Does not connect."""
    ssid = (ssid or "").strip()
    password = password or ""
    if not ssid or len(ssid.encode()) > 32:
        raise WifiError("Network name must be 1–32 bytes.")
    if password and not (8 <= len(password) <= 63 or re.fullmatch(r"[0-9a-fA-F]{64}", password)):
        raise WifiError("WiFi password must be 8–63 characters.")

    existing = _find_saved(ssid)
    if existing:
        if not password:
            raise WifiError(f"'{ssid}' is already saved. Enter its password to update it.")
        # modify in place: deleting and re-adding would drop the link if it's the active network
        args = ["connection", "modify", "uuid", existing["uuid"]]
        message = f"Updated the password for '{ssid}'."
    else:
        args = ["connection", "add", "type", "wifi", "con-name", ssid, "ssid", ssid,
                "connection.autoconnect", "yes"]
        message = f"Saved network '{ssid}'."
    if password:
        security = next((n["security"] for n in _visible_or_empty() if n["ssid"] == ssid), "")
        args += ["wifi-sec.key-mgmt", _key_mgmt(security), "wifi-sec.psk", password]
    if hidden:
        args += ["802-11-wireless.hidden", "yes"]
    _run(args)
    logger.info(message)
    return message


def _visible_or_empty():
    try:
        return visible_networks()
    except WifiError:
        return []


def forget_network(uuid):
    _check_uuid(uuid)
    saved = saved_networks()
    target = next((n for n in saved if n["uuid"] == uuid), None)
    if not target:
        raise WifiError("That network is not saved.")
    if target["active"]:
        raise WifiError("Can't forget the network the frame is using. Switch to another network first.")
    _run(["connection", "delete", "uuid", uuid])
    logger.info(f"Forgot network '{target['ssid']}'.")
    return f"Forgot network '{target['ssid']}'."


def switch_status():
    return dict(_last_switch)


def start_switch(uuid, delay=SWITCH_DELAY):
    """Validate, then switch to ``uuid`` in a background thread.

    The browser loses its connection when the frame changes network, so the
    caller must answer the request before the switch happens. If the new
    network doesn't come up, the previously active one is brought back.
    """
    _check_uuid(uuid)
    saved = saved_networks()
    target = next((n for n in saved if n["uuid"] == uuid), None)
    if not target:
        raise WifiError("That network is not saved.")
    if target["active"]:
        raise WifiError(f"The frame is already connected to '{target['ssid']}'.")
    if not _switch_lock.acquire(blocking=False):
        raise WifiError("A network switch is already in progress.")
    previous = next((n for n in saved if n["active"]), None)
    _last_switch.clear()
    _last_switch.update({"state": "switching", "ssid": target["ssid"]})
    threading.Thread(target=_switch, args=(target, previous, delay), daemon=True,
                     name="wifi-switch").start()
    return target["ssid"]


def _switch(target, previous, delay):
    try:
        time.sleep(delay)
        logger.info(f"Switching WiFi to '{target['ssid']}'")
        try:
            _run(["--wait", str(CONNECT_WAIT), "connection", "up", "uuid", target["uuid"]],
                 timeout=CONNECT_WAIT + 15)
            _last_switch.update({"state": "connected"})
            logger.info(f"Connected to '{target['ssid']}'")
            return
        except WifiError as e:
            logger.error(f"Could not connect to '{target['ssid']}': {e}")
            _last_switch.update({"state": "failed", "error": str(e)})
        if previous:
            logger.info(f"Reconnecting to '{previous['ssid']}'")
            try:
                _run(["--wait", str(CONNECT_WAIT), "connection", "up", "uuid", previous["uuid"]],
                     timeout=CONNECT_WAIT + 15)
                _last_switch["reverted_to"] = previous["ssid"]
            except WifiError as e:
                # NetworkManager's autoconnect keeps trying saved networks on its own
                logger.error(f"Could not reconnect to '{previous['ssid']}': {e}")
    finally:
        _switch_lock.release()
