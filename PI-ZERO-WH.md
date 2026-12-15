# InkyPi on a Raspberry Pi Zero WH

Performance work for running InkyPi on a **Raspberry Pi Zero WH** (ARMv6, 1 core @ 1 GHz,
512 MB RAM) with **Raspbian 13 Trixie 32-bit** and a **Waveshare `epd7in5_V2`** display,
installed with:

```bash
sudo bash install/install.sh -W epd7in5_V2
```

## Results

| | Before | After |
|---|---|---|
| InkyPi start (service start → web UI serving), cold boot | ~3 min 30 s | **20 s** |
| InkyPi restart (warm) | ~3 min 30 s | **9 s** |
| HTML-based plugins (11 of them) | crash: Chromium SIGILL on ARMv6 | render in 0.5–2.5 s |
| Weather plugin render | crash | 3.6 s first, **0.43 s** afterwards |
| Clock (Gradient face) render | 3.4 s + 3.4 s numpy import on first use | **0.44 s**, no numpy |
| Image Folder, 12 MP photo (crop / blurred padding) | 6.0 s / 7.7 s | **0.95 s / 1.2 s** |
| Image Upload, 12 MP photo / large PNG with blurred padding | 2.1 s / 4.4 s | **0.8 s / 2.7 s** |
| Wikipedia Picture of the Day | 4.7 s (full-size original) | **1.2 s** |
| Newspaper / APOD | 3.2 s / 1.3 s | **1.6 s / 1.0 s** |
| Full weather update, request → panel asleep | — | 11 s (≈3.5 s is the panel refresh) |
| Memory available after boot | 230 MB | 305 MB |
| InkyPi process RSS | — | 39 MB |
| Web page load (warm) | — | ~0.1 s |
| Newspaper plugin page | 9.5 s | **0.3 s** |
| First page view after a restart (template compile) | 1.1–1.5 s | **0.05–0.1 s** (`/settings` 0.8 s once: pytz timezone scan) |

## How the install works (for reference)

`install.sh` copies very little; the app runs from the git checkout:

| Path | What |
|---|---|
| `/usr/local/inkypi/src` → `<repo>/src` | symlink, the app runs from the repo |
| `/usr/local/inkypi/venv_inkypi/` | Python virtual environment |
| `/usr/local/inkypi/cli/` | plugin CLI |
| `/usr/local/bin/inkypi` | launcher (`inkypi run`) |
| `/etc/systemd/system/inkypi.service` | systemd unit |
| `<repo>/src/config/device.json` | device config, `display_type: epd7in5_V2` |
| `<repo>/src/display/waveshare_epd/epd7in5_V2.py` | Waveshare driver, downloaded by the installer |
| `/boot/firmware/config.txt` | SPI/I2C on, `dtoverlay=spi0-2cs` |

Do not move or delete the repo after installing.

## Baseline measurements (Phase 0)

- **Chromium does not run at all.** `chromium-headless-shell` exits with code 132 (`Illegal instruction`):
  Chromium is built for ARMv7+ with NEON, the Zero's CPU flags are `half thumb fastmult vfp edsp java tls`.
  11 default plugins (calendar, weather, countdown, year_progress, todo_list, rss, GitHub ×3, ai_text,
  screenshot) could therefore never produce an image.
- **Startup imports took 2.5 min** (31 s warm without CPU cap): `openai` 16.2 s, Inky library 5.0 s
  (loaded although a Waveshare display is used), `flask` 4.4 s, `pi_heif` 2.0 s.
- **Service capped at `CPUQuota=40%`**: on a single core every render and request ran at 0.4 of the CPU.
- **Full desktop (lightdm) running**, GPU split 64 MB, Wi-Fi power save on, cloud-init running every boot.
- Swap: zram already provided by Trixie's `rpi-swap` (no change needed).

## Plan

1. Measure first (above).
2. Service/OS quick wins: remove CPU cap, relax memory limit, Wi-Fi power save off, headless GPU
   settings, disable unneeded services, console boot, CPU governor.
3. Installer: keep the venv on reinstall, precompile bytecode.
4. Display pipeline: skip the extra full `Clear()` refresh, skip no-op image operations, faster PNG saves.
5. Python startup/runtime: lazy heavy imports, load only the configured display driver, 2 web threads,
   browser caching of static assets.
6. Rendering: rewrite all HTML/Chromium plugins to draw directly with Pillow.

## Implemented changes

### Rendering: Chromium → Pillow
- New `src/utils/pil_render.py`: `PluginCanvas` reproduces the base `plugin.html` layout (background
  color/image, margins, frames, 1.5vw padding, text color) and provides text helpers (CSS-style line
  boxes, wrapping, truncation, font fitting) and a cached icon loader.
- Ported plugins (old `render/` HTML/CSS removed):
  - `year_progress`, `countdown`, `todo_list`, `rss`, `ai_text`
  - `github` (contributions, stars, sponsors) — `github_render.py`, logo/star rasterized to `icons/`
  - `weather` — `weather_render.py`: header, current conditions, data points, hourly chart
    (temperature curve + gradient, precipitation bars, rain amounts, icons), forecast with moon phases
  - `calendar` — `calendar_render.py`: `dayGridMonth`, `dayGrid`, `timeGridDay`, `timeGridWeek`,
    `timeGrid`, `listMonth`; multi-day bars, overlapping events, "+N more", now indicator, weekends
    toggle, first day of week, 12h/24h; localized names via **Babel** (new dependency `babel==2.17.0`)
- Each port was compared side by side with the original Chromium output.
- `screenshot` cannot be ported (needs a browser). Its `plugin-info.json` declares
  `"requires_chromium": true`, and `Config.read_plugins_list()` hides such plugins on ARMv6
  (`chromium_unsupported_reason()` in `utils/image_utils.py`); if run anyway it fails with a clear message.
- Known limitation: the bundled fonts have no CJK glyphs.

### Startup and runtime
- Lazy imports: `openai` (ai_text, ai_image), `feedparser` (rss, comic),
  `icalendar`/`recurring_ical_events` (calendar).
- `display_manager.py` imports only the configured display driver.
- `inkypi.py`: static JS/CSS/fonts/icons cached by browsers for a day (`static/images` still
  revalidated); waitress `threads=2` so the UI stays responsive during a refresh.
- Icon cache with `reducing_gap` resampling (weather 3.6 s → 0.43 s on repeat renders).

### Web UI fixes
- The current image on the home page could stay stale for up to a day: the static-asset caching
  (`utils/web.py`) was meant to skip `static/images/`, but Flask passes the absolute file path, so the
  exclusion never matched. It now checks the requested static filename.
- `/api/current_image` sent local time labelled as GMT in `Last-Modified`; it now sends real GMT.
- Plugin forms open with the settings of the last **Update Now** for that plugin (stored per plugin
  in `device.json` as `last_plugin_settings`); playlist instances still open with their own settings.
  Settings are saved before rendering, so they are kept even if the update fails.
- Toggles that keep `'true'`/`'false'` in their value (`onclick="this.value = this.checked ..."`) only
  updated it when clicked, so a toggle prefilled as on was submitted as `'false'` and the feature turned
  off. `plugin.html` now syncs every such toggle with its checked state before submitting (20 toggles
  across all plugins), and the RSS (Include Images), Image Album / Image Upload (Random Order),
  AI Image (Randomize Prompt) and Comic (Title Caption) forms only prefill a toggle as on when the saved
  value is `'true'`. Plugins already used with Update Now may need that toggle set once more.

### Clock plugin
- The Gradient Clock face computed its conic gradient per pixel with numpy (`arctan2` over the whole
  frame, twice): 3.4 s per render on the Zero plus 3.4 s to import numpy. It is now drawn as ~0.5° wedge
  polygons that Pillow fills in C (0.44 s), and the hands use `math` instead of numpy, so the clock no
  longer imports numpy at all. Output matches the old renderer (differences only on the 1 px seam
  behind a hand, <0.1% of pixels).
- Fixed a crash of the Gradient Clock on small displays (e.g. 250×122): hand caps got a negative radius.
- Digital, Divided and Word faces were already fast (0.09–0.26 s).

### Image plugins and network
Measured in-process on the Pi Zero (warm, as in the running service) with a 12 MP JPEG and a
3000×2250 PNG; timings are in the results table above.
- JPEGs are decoded at a reduced scale (draft mode, 1/2–1/8) that still covers the display, also
  when a plugin loads the image without resizing (Image Folder, Image Upload with padding, Wikipedia
  POTD, RSS thumbnails). The requested size follows the photo's EXIF orientation, so rotated photos
  still cover the display (`draft_for_display()` in `utils/image_utils.py`).
- New `fit_image()` / `contain_image()` / `pad_image_color()` replace `ImageOps.fit/contain/pad`: one
  resize with `reducing_gap` (crop box included) instead of a full-size LANCZOS pass; output matches
  `ImageOps` (mean difference ≤ 0.35/255). `pad_image_blur()` builds the blurred background from the
  already shrunk photo instead of resizing the original a second time.
- Removed two `gc.collect()` calls per image in the low-memory loader (~0.3 s on the Zero).
- Weather, calendar, RSS, GitHub and `get_image()` use the shared HTTP session
  (`utils/http_client.py`) instead of `requests.get`: each new SSL context loads the CA bundle
  (~0.37 s on the Zero) and connections are reused.
- Wikipedia POTD downloads a standard-size Wikimedia thumbnail just large enough to cover the display
  (e.g. 960 px instead of a 5714×8604 original). This also makes video/SVG pictures of the day work
  (Wikimedia serves a JPEG/PNG still).
- Remaining time is mostly network (Image URL / Unsplash / APOD depend on the source image size) and
  PNG decoding (no reduced-scale decode for PNG).

### Web UI page loads
Measured from the LAN against the Pi (HTML and every local asset of each page).
- `/plugin/newspaper` took 9.5 s on every view: the settings template built the location list with
  an O(n²) Jinja loop (`selectattr` over all ~450 newspapers for each of 348 cities). The list is now
  computed once in `newspaper.py` (identical options) → 0.3 s.
- Plugin icons and previews (`/images/<plugin>/...`, ~25 files on the home page, up to 243 KB each) were
  sent with `no-cache`, so every page view revalidated them; they are now cached for a day like other
  static assets. The current display image is still always revalidated.
- Compiled Jinja templates are cached on disk (`/var/tmp/inkypi-templates`, override with
  `INKYPI_TEMPLATE_CACHE`), so the first view of each page after a restart no longer recompiles it.

### WiFi networks (Settings page)
The Settings page has a **WiFi** section (`src/utils/wifi.py`, `src/blueprints/wifi.py`) for moving the
frame to another network, e.g. when it is given away:
- Lists saved networks (connected / in range with signal / not in range) and nearby networks.
- **Save network** adds a network or updates a saved network's password; it does not switch.
  WPA3-only networks get `sae`, everything else `wpa-psk`. Saved networks autoconnect, so the frame
  joins one by itself when the current network is out of range.
- **Connect** answers the request first, then switches after 2 s (the browser loses the page). If the
  new network doesn't come up within 30 s, the previous one is reconnected and the page shows why.
- **Forget** refuses the network in use.
- Uses `nmcli` directly: the service runs as root, so no sudo or polkit rule is needed. Running the
  service as a normal user would need a polkit rule, because Raspberry Pi OS only allows network changes
  from active local sessions.
- Like the rest of the web UI there is no login: anyone on the frame's network can change it.

### Idle CPU
- Waveshare BUSY pin (`epdconfig.py`): `gpiozero.InputDevice` instead of `Button`. `Button` enables
  edge events, and lgpio then runs a thread that wakes ~1600–3000 times a second even while the
  display sleeps; the drivers only poll the pin value.
- The home page no longer polls the current image from background browser tabs.
- The refresh loop no longer sleeps a full interval when an update was requested while the previous
  refresh was still running.

### Display pipeline
- `waveshare_display.py`: the full `Clear()` before every update is off by default
  (saves a full ~4 s refresh). Re-enable with `"waveshare_clear_before_display": true` in `device.json`.
- Panel power (brownout resets): switching on the HAT's panel power (GPIO 18) was seen to hard-reset
  the Pi Zero within a second, at boot and at idle, even on a 5 V / 3 A supply (roughly 1 power-up
  in 3). On ARMv6 boards the panel power now stays on between refreshes (the panel still
  deep-sleeps), so it is switched on once per InkyPi start instead of at every refresh. Override
  with `"waveshare_keep_panel_power": false` in `device.json`.
- `image_utils.py`: skip rotation at 0° and resizing when the size already matches;
  `save_png()` with `compress_level=1` used for the current and plugin images.

### Service and installer
- `install/inkypi.service`: removed `CPUQuota=40%`; `Nice=5`, `MemoryHigh=250M`, `MemoryMax=350M`.
- `install/install.sh`: reinstall keeps the virtual environment; bytecode precompiled; vendor download
  runs from the repo root (it silently failed when run from `install/`); runs the OS tuning script
  automatically on low-resource boards (one CPU core or under 1 GB RAM), `-T` skips it.
- `install/install.sh` and `install/update.sh` skip `chromium-headless-shell` (~220 MB) on ARMv6, and
  purge `chromium-headless-shell` / `chromium-common` if an earlier install left them behind (no
  `autoremove`, so shared libraries Pillow may use are kept).

### OS tuning: `install/tune_low_resource.sh`
Applied automatically by `install.sh` on low-resource boards. To run it by hand (e.g. after installing
with `-T`); it is idempotent:
```bash
sudo bash install/tune_low_resource.sh [--keep-desktop] [--keep-bluetooth]
sudo reboot
```
- Boot to console (`multi-user.target`) instead of the desktop
- Wi-Fi power saving off (NetworkManager `wifi.powersave = 2`)
- `config.txt`: `gpu_mem=16`, KMS overlay and audio off, camera/display auto-detect off,
  `dtoverlay=disable-bt` (backup in `config.txt.inkypi.bak`)
- Memory cgroup enabled (`cgroup_enable=memory` in `cmdline.txt`, backup in `cmdline.txt.inkypi.bak`).
  Raspberry Pi OS boots with `cgroup_disable=memory`, which silently turns off `MemoryHigh`/`MemoryMax`
  in `inkypi.service`; without them a runaway render can starve the whole board (SSH, Wi-Fi) until the
  watchdog resets it
- Disabled: bluetooth, hciuart, cups, udisks2, rpcbind/NFS client, ModemManager, triggerhappy,
  man-db / apt-daily / apt-daily-upgrade / dpkg-db-backup timers
  (**run `sudo apt update && sudo apt upgrade` manually**)
- cloud-init disabled after the first boot (`/etc/cloud/cloud-init.disabled`)
- CPU governor `performance` (`inkypi-cpu-governor.service`)
- journald kept on disk (persistent across reboots) and limited to 32 MB
- The script header documents how to undo each change.

### Docs and tests
- `docs/troubleshooting.md`: "Running on a Pi Zero W / low-resource boards"; README link.
- `docs/building_plugins.md`: Pillow rendering recommended for plugin authors.
- `tests/test_pil_rendering.py`: renders every ported plugin/view at 800×480, 480×800 and 250×122.
  Other tests cover the web UI, WiFi, playlist API, overnight re-render, scheduled refresh, panel power, Yr weather,
  wall calendar and APOD captions. Run with `PYTHONPATH=src pytest tests`.

## Features and fixes added in this fork
Not performance work, but added while running the frame on the Pi Zero.

- **Playlist HTTP API** (`src/blueprints/playlist.py`), e.g. for an iOS Shortcut:
  - `GET /api/playlists/active` lists the active playlist's plugins with ready-made titles (the one on
    screen marked ▶), plus a plain `titles` list.
  - `POST /api/playlists/active/jump` with `{"index": n}` or `{"title": "..."}` (▶ mark optional) shows
    that plugin and continues the cycle from it. Returns 202 as soon as the update is queued, so the
    caller does not time out on slow renders; 409 if the playlist changed since it was listed.
  - Errors come back as `{"error": "..."}`. Outside every playlist's hours both calls return 404, saying
    when the playlists run ("No playlist is active right now (Default runs 07:30-21:30)"). Every rejected
    call is logged as a `Remote API request rejected.` warning, so a failed Shortcut run shows up in the
    journal. *Get Contents of URL* does not fail on a 404, it just returns that body, so the Shortcut
    should check it: *Get Dictionary Value* `error`, and *If* it has any value, *Show Alert* with it and
    *Stop This Shortcut*.
- **Overnight screen**: outside playlist hours the screen keeps its last image. Once a new day starts
  (the first check after midnight), the refresh loop re-renders the plugin on screen once, so a calendar
  left up in the evening shows today's date in the morning (`RefreshTask._new_day_refresh`).
- **Weather**:
  - **Yr (MET Norway)** provider (`yr.py`), no API key needed. Follows met.no's terms (coordinates
    rounded to 4 decimals, `Expires`/`If-Modified-Since` caching); sun/moon times computed locally with
    `astral`, air quality from Open-Meteo.
  - **Language** setting (English, Estonian): data point labels, "Feels Like", "Last refresh", header
    date and forecast day names. The Babel date helper is shared with the calendar
    (`utils/date_locale.py`). Settings saved without a language render in English.
  - Open-Meteo fixes: the Visibility tile crashed when no hourly value matched; air quality matched
    hours in the system time zone instead of the location's.
- **Calendar**: with no calendar URL the plugin renders a plain wall calendar of the current month
  (today inverted, weekends semi-bold) with no network request, instead of failing. Blank URL entries
  are skipped.
- **APOD**: optional title and/or date caption in the top left corner, with date format and font size
  options; black or white text depending on the image behind it.
- **Scheduled refresh fix** (`model.py`): a plugin scheduled for HH:MM regenerated on every playlist
  turn before that time each day, and could miss a day when it had not refreshed for over a day. It now
  refreshes once the most recent scheduled time has passed and the latest refresh predates it.

## Remaining ideas

- **OS boot** still takes ~2 min 20 s before InkyPi starts: NetworkManager triggers Raspberry Pi OS's
  netplan generator (a Python process, ~20 s per run on this CPU) twice.
- **Waveshare driver** `ReadBusy()` busy-polls the panel without sleeping during a refresh (100% CPU
  for ~3.5 s); it is downloaded from Waveshare and not part of this repo.
- Set the device **timezone** in InkyPi settings (unset defaults to America/New_York).
