from flask import Blueprint, request, jsonify, current_app, render_template
from utils.time_utils import calculate_seconds
import json
from datetime import datetime, timedelta
import os
import logging
from utils.app_utils import resolve_path, handle_request_files, parse_form
from refresh_task import PlaylistRefresh


logger = logging.getLogger(__name__)
playlist_bp = Blueprint("playlist", __name__)

@playlist_bp.route('/add_plugin', methods=['POST'])
def add_plugin():
    device_config = current_app.config['DEVICE_CONFIG']
    refresh_task = current_app.config['REFRESH_TASK']
    playlist_manager = device_config.get_playlist_manager()

    try:
        plugin_settings = parse_form(request.form)
        refresh_settings = json.loads(plugin_settings.pop("refresh_settings"))
        plugin_id = plugin_settings.pop("plugin_id")

        playlist = refresh_settings.get('playlist')
        instance_name = refresh_settings.get('instance_name')
        if not playlist:
            return jsonify({"error": "Playlist name is required"}), 400
        if not instance_name or not instance_name.strip():
            return jsonify({"error": "Instance name is required"}), 400
        if not all(char.isalpha() or char.isspace() or char.isnumeric() for char in instance_name):
            return jsonify({"error": "Instance name can only contain alphanumeric characters and spaces"}), 400
        refresh_type = refresh_settings.get('refreshType')
        if not refresh_type or refresh_type not in ["interval", "scheduled"]:
            return jsonify({"error": "Refresh type is required"}), 400

        existing = playlist_manager.find_plugin(plugin_id, instance_name)
        if existing:
            return jsonify({"error": f"Plugin instance '{instance_name}' already exists"}), 400

        if refresh_type == "interval":
            unit, interval = refresh_settings.get('unit'), refresh_settings.get("interval")
            if not unit or unit not in ["minute", "hour", "day"]:
                return jsonify({"error": "Refresh interval unit is required"}), 400
            if not interval:
                return jsonify({"error": "Refresh interval is required"}), 400
            refresh_interval_seconds = calculate_seconds(int(interval), unit)
            refresh_config = {"interval": refresh_interval_seconds}
        else:
            refresh_time = refresh_settings.get('refreshTime')
            if not refresh_settings.get('refreshTime'):
                return jsonify({"error": "Refresh time is required"}), 400
            refresh_config = {"scheduled": refresh_time}

        plugin_settings.update(handle_request_files(request.files))
        plugin_dict = {
            "plugin_id": plugin_id,
            "refresh": refresh_config,
            "plugin_settings": plugin_settings,
            "name": instance_name
        }
        result = playlist_manager.add_plugin_to_playlist(playlist, plugin_dict)
        if not result:
            return jsonify({"error": "Failed to add to playlist"}), 500

        device_config.write_config()
    except Exception as e:
        return jsonify({"error": f"An error occurred: {str(e)}"}), 500
    return jsonify({"success": True, "message": "Scheduled refresh configured."})

@playlist_bp.route('/playlist')
def playlists():
    device_config = current_app.config['DEVICE_CONFIG']
    playlist_manager = device_config.get_playlist_manager()
    refresh_info = device_config.get_refresh_info()
    plugins_list = device_config.get_plugins()

    return render_template(
        'playlist.html',
        playlist_config=playlist_manager.to_dict(),
        refresh_info=refresh_info.to_dict(),
        plugins={p["id"]: p for p in plugins_list}
    )

@playlist_bp.route('/create_playlist', methods=['POST'])
def create_playlist():
    device_config = current_app.config['DEVICE_CONFIG']
    playlist_manager = device_config.get_playlist_manager()

    data = request.json
    playlist_name = data.get("playlist_name")
    start_time = data.get("start_time")
    end_time = data.get("end_time")

    if not playlist_name or not playlist_name.strip():
        return jsonify({"error": "Playlist name is required"}), 400
    if not start_time or not end_time:
        return jsonify({"error": "Start time and End time are required"}), 400

    try:
        playlist = playlist_manager.get_playlist(playlist_name)
        if playlist:
            return jsonify({"error": f"Playlist with name '{playlist_name}' already exists"}), 400

        result = playlist_manager.add_playlist(playlist_name, start_time, end_time)
        if not result:
            return jsonify({"error": "Failed to create playlist"}), 500

        # save changes to device config file
        device_config.write_config()

    except Exception as e:
        logger.exception("EXCEPTION CAUGHT: " + str(e))
        return jsonify({"error": f"An error occurred: {str(e)}"}), 500

    return jsonify({"success": True, "message": "Created new Playlist!"})


@playlist_bp.route('/update_playlist/<string:playlist_name>', methods=['PUT'])
def update_playlist(playlist_name):
    device_config = current_app.config['DEVICE_CONFIG']
    playlist_manager = device_config.get_playlist_manager()

    data = request.get_json()

    new_name = data.get("new_name")
    start_time = data.get("start_time")
    end_time = data.get("end_time")
    if not new_name or not start_time or not end_time:
        return jsonify({"success": False, "error": "Missing required fields"}), 400

    playlist = playlist_manager.get_playlist(playlist_name)
    if not playlist:
        return jsonify({"error": f"Playlist '{playlist_name}' does not exist"}), 400

    result = playlist_manager.update_playlist(playlist_name, new_name, start_time, end_time)
    if not result:
        return jsonify({"error": "Failed to delete playlist"}), 500
    device_config.write_config()

    return jsonify({"success": True, "message": f"Updated playlist '{playlist_name}'!"})

@playlist_bp.route('/delete_playlist/<string:playlist_name>', methods=['DELETE'])
def delete_playlist(playlist_name):
    device_config = current_app.config['DEVICE_CONFIG']
    playlist_manager = device_config.get_playlist_manager()

    if not playlist_name:
        return jsonify({"error": f"Playlist name is required"}), 400

    playlist = playlist_manager.get_playlist(playlist_name)
    if not playlist:
        return jsonify({"error": f"Playlist '{playlist_name}' does not exist"}), 400

    # Delete all images associated with plugin instances in this playlist
    from blueprints.plugin import _delete_plugin_instance_images
    for plugin_instance in playlist.plugins:
        _delete_plugin_instance_images(device_config, plugin_instance)

    playlist_manager.delete_playlist(playlist_name)
    device_config.write_config()

    return jsonify({"success": True, "message": f"Deleted playlist '{playlist_name}'!"})

@playlist_bp.app_template_filter('format_relative_time')
def format_relative_time(iso_date_string):
    # Parse the input ISO date string
    dt = datetime.fromisoformat(iso_date_string)

    # Get the timezone from the parsed datetime
    if dt.tzinfo is None:
        raise ValueError("Input datetime doesn't have a timezone.")

    # Get the current time in the same timezone as the input datetime
    now = datetime.now(dt.tzinfo)
    delta = now - dt

    # Compute time difference
    diff_seconds = delta.total_seconds()
    diff_minutes = diff_seconds / 60

    # Define formatting
    time_format = "%I:%M %p"  # Example: 04:30 PM
    month_day_format = "%b %d at " + time_format  # Example: Feb 12 at 04:30 PM

    # Determine relative time string
    if diff_seconds < 120:
        return "just now"
    elif diff_minutes < 60:
        return f"{int(diff_minutes)} minutes ago"
    elif dt.date() == now.date():
        return "today at " + dt.strftime(time_format).lstrip("0")
    elif dt.date() == (now.date() - timedelta(days=1)):
        return "yesterday at " + dt.strftime(time_format).lstrip("0")
    else:
        return dt.strftime(month_day_format).replace(" 0", " ")  # Removes leading zero in day


def _active_playlist():
    """Returns the playlist active right now, the same way the refresh loop picks it."""
    device_config = current_app.config['DEVICE_CONFIG']
    refresh_task = current_app.config['REFRESH_TASK']
    playlist_manager = device_config.get_playlist_manager()
    return playlist_manager.determine_active_playlist(refresh_task.get_current_datetime())


SHOWING_MARK = "▶ "


def _plugin_title(device_config, plugin_instance, showing=False):
    """Menu label for a plugin instance, e.g. "Weather · Tallinn"; the one on screen gets SHOWING_MARK."""
    plugin_config = device_config.get_plugin(plugin_instance.plugin_id) or {}
    display_name = plugin_config.get("display_name", plugin_instance.plugin_id)
    title = plugin_instance.name
    if display_name.lower() != plugin_instance.name.lower():
        title = f"{display_name} · {plugin_instance.name}"
    return SHOWING_MARK + title if showing else title


def _api_error(message, status):
    """JSON error for the remote-control API, logged so failed Shortcut calls show up in the journal."""
    logger.warning(f"Remote API request rejected. | {request.method} {request.path} | status: {status} | error: {message}")
    return jsonify({"error": message}), status


def _no_active_playlist_message(device_config):
    """Says when the playlists run, e.g. "No playlist is active right now (Default runs 07:30-21:30)"."""
    playlists = device_config.get_playlist_manager().playlists
    hours = ", ".join(f"{p.name} runs {p.start_time}-{p.end_time}" for p in playlists)
    return f"No playlist is active right now ({hours})" if hours else "No playlist is active right now"


@playlist_bp.route('/api/playlists/active', methods=['GET'])
def get_active_playlist():
    """Lists the plugins of the active playlist, for remote controls such as an iOS Shortcut."""
    device_config = current_app.config['DEVICE_CONFIG']
    playlist = _active_playlist()
    if not playlist:
        return _api_error(_no_active_playlist_message(device_config), 404)

    refresh_info = device_config.get_refresh_info()
    plugins = []
    for index, plugin_instance in enumerate(playlist.plugins):
        showing = (refresh_info is not None
                   and refresh_info.playlist == playlist.name
                   and refresh_info.plugin_id == plugin_instance.plugin_id
                   and refresh_info.plugin_instance == plugin_instance.name)
        plugins.append({
            "index": index,
            "playlist": playlist.name,
            "plugin_id": plugin_instance.plugin_id,
            "name": plugin_instance.name,
            "title": _plugin_title(device_config, plugin_instance, showing),
            "showing": showing,
        })

    # "titles" is a plain list of strings, which an iOS Shortcut can show with Choose from List
    # and send back as {"title": ...} without having to map the choice back to an index.
    return jsonify({"playlist": playlist.name, "titles": [p["title"] for p in plugins], "plugins": plugins})


@playlist_bp.route('/api/playlists/active/jump', methods=['POST'])
def jump_in_active_playlist():
    """Shows one plugin of the active playlist now, and continues the cycle from it.

    Body is either {"title": "Weather · Tallinn"} (one of the titles from GET /api/playlists/active, with or
    without the ▶ mark) or {"index": 3}, optionally with the "playlist", "plugin_id" and "name" listed alongside it.
    These must still match, so a stale list cannot show the wrong plugin.
    Returns as soon as the update is queued; the display refreshes in the background.
    """
    device_config = current_app.config['DEVICE_CONFIG']
    refresh_task = current_app.config['REFRESH_TASK']
    data = request.get_json(force=True, silent=True)
    if not isinstance(data, dict):
        return _api_error("Expected a JSON object", 400)

    playlist = _active_playlist()
    if not playlist:
        return _api_error(_no_active_playlist_message(device_config), 404)

    if "title" in data:
        title = str(data["title"]).strip()
        if title.startswith(SHOWING_MARK.strip()):
            title = title[len(SHOWING_MARK.strip()):].strip()
        matches = [p for p in playlist.plugins if _plugin_title(device_config, p) == title]
        if len(matches) != 1:
            return _api_error("The playlist changed, fetch the plugin list again", 409)
        plugin_instance = matches[0]
    else:
        try:
            index = int(data.get("index"))
        except (TypeError, ValueError):
            return _api_error("Send a 'title' or a numeric 'index'", 400)
        if not 0 <= index < len(playlist.plugins):
            return _api_error(f"'index' must be between 0 and {len(playlist.plugins) - 1}", 400)
        plugin_instance = playlist.plugins[index]

    expected = {"playlist": playlist.name, "plugin_id": plugin_instance.plugin_id, "name": plugin_instance.name}
    for key, value in expected.items():
        if key in data and data[key] != value:
            return _api_error("The playlist changed, fetch the plugin list again", 409)

    if not refresh_task.request_update(PlaylistRefresh(playlist, plugin_instance, move_cycle=True)):
        return _api_error("The refresh task is not running", 503)

    logger.info(f"Jump requested. | playlist: {playlist.name} | plugin_instance: {plugin_instance.name}")
    return jsonify({"success": True, "message": f"Showing {plugin_instance.name}"}), 202
