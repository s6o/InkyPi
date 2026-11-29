"""Flask application class used by InkyPi."""

from flask import Flask, request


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
