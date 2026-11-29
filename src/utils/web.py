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
