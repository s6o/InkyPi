"""Flask application class used by InkyPi."""

import logging
import os
import tempfile

from flask import Flask, request

logger = logging.getLogger(__name__)


class InkyPiFlask(Flask):
    """Flask app that lets browsers cache static assets.

    Serving JS/CSS/fonts/icons on every page load is slow on a Pi Zero, so
    they are cached for a day. Files under static/images (e.g. the current
    display image) change at runtime and are always revalidated.
    """
    STATIC_MAX_AGE = 24 * 60 * 60

    def inject_url_defaults(self, endpoint, values):
        """Add the file's mtime to static URLs (``main.css?v=1764506901``).

        Browsers cache static files for a day, so without a version in the URL
        an updated stylesheet or script would only show up a day later.
        """
        super().inject_url_defaults(endpoint, values)
        if endpoint == "static" and "v" not in values and self.static_folder:
            try:
                values["v"] = int(os.path.getmtime(os.path.join(self.static_folder, values["filename"])))
            except (OSError, KeyError, TypeError):
                pass

    def get_send_file_max_age(self, filename):
        # Flask may call this with the absolute file path, so look at the
        # requested static filename instead.
        if request.endpoint == "static":
            static_name = (request.view_args or {}).get("filename", "")
            if not static_name.replace("\\", "/").startswith("images/"):
                return self.STATIC_MAX_AGE
        return super().get_send_file_max_age(filename)


def enable_template_bytecode_cache(app, cache_dir=None):
    """Cache compiled Jinja templates on disk.

    Compiling a page template takes over a second on a Pi Zero, so without a
    cache the first view of every page after a restart is slow. Jinja checks
    the template source checksum, so edited templates are recompiled.
    """
    from jinja2 import FileSystemBytecodeCache
    if cache_dir is None:
        base = "/var/tmp" if os.path.isdir("/var/tmp") else tempfile.gettempdir()
        cache_dir = os.environ.get("INKYPI_TEMPLATE_CACHE", os.path.join(base, "inkypi-templates"))
    try:
        os.makedirs(cache_dir, exist_ok=True)
        app.jinja_env.bytecode_cache = FileSystemBytecodeCache(cache_dir)
    except OSError as e:
        logger.warning(f"Template bytecode cache disabled: {e}")
