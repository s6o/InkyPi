"""Download of the TTP data files and refresh of the local database (PLAN.md section 5).

Two requests per check (routes.txt, stops.txt), spaced 0.5-2 s apart, with a
browser User-Agent and conditional GET headers, so an unchanged data set costs two
'304 Not Modified' responses. At most one check per max_age (default 24 h); after
a failed check the next attempt waits RETRY_AFTER while a usable database exists.

Bookkeeping (ETags, timestamps, last error) is kept in cache/state.json, separate
from the read-only database. The raw files are cached too, so a 304 on one file and
a 200 on the other can still rebuild the database.
"""

import json
import logging
import os
import random
import threading
import time

from plugins.tallinn_transport import ttp_db

logger = logging.getLogger(__name__)

BASE_URL = "https://transport.tallinn.ee/data/"
FILES = ("routes.txt", "stops.txt")
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0"
REQUEST_GAP = (0.5, 2.0)        # seconds between requests (README: 500 ms - 2 s)
TIMEOUT = 30
MAX_AGE = 24 * 3600
RETRY_AFTER = 3600
STALE_AFTER = 3 * 24 * 3600     # footer warning when the last successful check is older

DEFAULT_CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache")
DB_NAME = "ttp.sqlite"
STATE_NAME = "state.json"

_lock = threading.Lock()


class TTPData:
    """Paths of one cache directory plus the refresh logic."""

    def __init__(self, cache_dir=DEFAULT_CACHE_DIR, session=None, clock=time.time, sleep=time.sleep):
        self.cache_dir = cache_dir
        self.db_path = os.path.join(cache_dir, DB_NAME)
        self.state_path = os.path.join(cache_dir, STATE_NAME)
        self.store = ttp_db.TTPStore(self.db_path)
        self._session = session
        self._clock = clock
        self._sleep = sleep

    # ------------------------------------------------------------- state
    def load_state(self):
        try:
            with open(self.state_path, encoding="utf-8") as f:
                state = json.load(f)
                return state if isinstance(state, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_state(self, state):
        os.makedirs(self.cache_dir, exist_ok=True)
        tmp = self.state_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=1)
        os.replace(tmp, self.state_path)

    def _raw_path(self, name):
        return os.path.join(self.cache_dir, name)

    def _write_raw(self, name, text):
        tmp = self._raw_path(name) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, self._raw_path(name))

    def status(self):
        """Summary for the settings page and the screen footer."""
        state = self.load_state()
        ready = self.store.is_ready()
        meta = self.store.meta() if ready else {}
        last_check = state.get("last_check")
        return {
            "ready": ready,
            "last_check": last_check,
            "last_import": state.get("last_import"),
            "last_error": state.get("last_error"),
            "valid_until": int(meta["valid_until"]) if meta.get("valid_until") else None,
            "stale": bool(ready and (not last_check or self._clock() - last_check > STALE_AFTER)),
        }

    # ------------------------------------------------------------- refresh
    def _http(self):
        if self._session is None:
            import requests  # lazy: keeps plugin import cheap on the Pi Zero
            self._session = requests.Session()
        return self._session

    def _get(self, name, state, conditional):
        headers = {
            "User-Agent": USER_AGENT,
            "Accept": "text/plain,*/*;q=0.8",
            "Accept-Encoding": "gzip, deflate",
            "Accept-Language": "et,en;q=0.8",
            "Referer": "https://transport.tallinn.ee/",
        }
        cached = state.get("files", {}).get(name, {})
        if conditional:
            if cached.get("etag"):
                headers["If-None-Match"] = cached["etag"]
            if cached.get("last_modified"):
                headers["If-Modified-Since"] = cached["last_modified"]
        response = self._http().get(BASE_URL + name, headers=headers, timeout=TIMEOUT)
        if response.status_code == 304:
            return None, cached
        if response.status_code != 200:
            raise RuntimeError(f"{name}: HTTP {response.status_code}")
        text = response.content.decode("utf-8-sig")
        info = {"etag": response.headers.get("ETag"), "last_modified": response.headers.get("Last-Modified")}
        return text, info

    def ensure_data(self, max_age=MAX_AGE, force=False):
        """Make sure a usable database exists and check for new data when due.

        Returns status(). Raises RuntimeError only when no usable database exists
        and the download/import failed; with an existing database errors are logged
        and the old data keeps being used."""
        with _lock:
            state = self.load_state()
            ready = self.store.is_ready()
            now = self._clock()
            if ready and not force:
                if now - state.get("last_check", 0) < max_age:
                    return self.status()
                if state.get("last_error") and now - state.get("last_attempt", 0) < RETRY_AFTER:
                    return self.status()

            state["last_attempt"] = now
            try:
                self._refresh(state, ready)
                state["last_check"] = now
                state.pop("last_error", None)
            except Exception as e:  # network, HTTP, parse or import failure
                state["last_error"] = f"{type(e).__name__}: {e}"
                self._save_state(state)
                if not ready:
                    raise RuntimeError(f"Could not download Tallinn transport data: {e}") from e
                logger.warning("TTP data refresh failed, keeping existing data: %s", e)
                return self.status()
            self._save_state(state)
            return self.status()

    def _refresh(self, state, ready):
        texts, infos, changed = {}, {}, False
        for i, name in enumerate(FILES):
            if i:
                self._sleep(random.uniform(*REQUEST_GAP))
            conditional = ready and os.path.isfile(self._raw_path(name))
            text, info = self._get(name, state, conditional)
            if text is None:
                with open(self._raw_path(name), encoding="utf-8") as f:
                    text = f.read()
            else:
                changed = True
            texts[name], infos[name] = text, info

        if not changed and ready:
            logger.info("TTP data unchanged")
            return

        source = {f"{name}_last_modified": infos[name].get("last_modified") or "" for name in FILES}
        meta = ttp_db.build_db(self.db_path, texts["stops.txt"], texts["routes.txt"], source)
        # Raw copies and validators are stored only after a successful import.
        for name in FILES:
            self._write_raw(name, texts[name])
        state["files"] = infos
        state["last_import"] = self._clock()
        state["data_version"] = state.get("data_version", 0) + 1
        logger.info("TTP data imported: %s stops, %s routes, %s variants",
                    meta["stop_count"], meta["route_count"], meta["variant_count"])
