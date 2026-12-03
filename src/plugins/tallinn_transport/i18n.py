"""English / Estonian labels of the Tallinn transport plugin (PLAN.md D10).

Stop and route names always stay as in the TTP data (Estonian). SETTINGS is
handed to settings.html as JSON so the form can switch language without a reload.
"""

DEFAULT_LANGUAGE = "en"

LANGUAGES = {
    "en": "English",
    "et": "Eesti",
}

TRANSPORT_LABELS = {
    "en": {"bus": "Bus", "trol": "Trolleybus", "tram": "Tram"},
    "et": {"bus": "Buss", "trol": "Troll", "tram": "Tramm"},
}

SETTINGS = {
    "en": {
        "language": "Language",
        "fontSize": "Font Size",
        "routes": "Routes",
        "route": "Route",
        "transport": "Transport",
        "routeNum": "Route",
        "direction": "Direction",
        "fromStop": "Departure stop",
        "toStop": "Destination stop",
        "addRoute": "Add route",
        "remove": "Remove route",
        "choose": "Choose…",
        "loading": "Loading…",
        "dataStatus": "Transport data",
        "dataUpdated": "checked {date}",
        "dataDownloading": "Downloading Tallinn transport data…",
        "dataMissing": "Transport data has not been downloaded yet.",
        "dataError": "Download failed: {error}",
        "checkUpdates": "Check for updates",
        "retry": "Retry",
        "notFound": "Saved value is no longer in the timetable data, please choose again.",
        "hint": "The screen shows the departures at the time it was drawn: refresh it every 5–15 minutes.",
    },
    "et": {
        "language": "Keel",
        "fontSize": "Kirja suurus",
        "routes": "Liinid",
        "route": "Liin",
        "transport": "Transport",
        "routeNum": "Liin",
        "direction": "Suund",
        "fromStop": "Lähtepeatus",
        "toStop": "Sihtpeatus",
        "addRoute": "Lisa liin",
        "remove": "Eemalda liin",
        "choose": "Vali…",
        "loading": "Laadin…",
        "dataStatus": "Sõiduplaanid",
        "dataUpdated": "kontrollitud {date}",
        "dataDownloading": "Laadin Tallinna ühistranspordi andmeid…",
        "dataMissing": "Sõiduplaane pole veel alla laaditud.",
        "dataError": "Allalaadimine ebaõnnestus: {error}",
        "checkUpdates": "Kontrolli uuendusi",
        "retry": "Proovi uuesti",
        "notFound": "Salvestatud valikut pole enam sõiduplaanis, palun vali uuesti.",
        "hint": "Ekraan näitab väljumisi joonistamise hetkel: värskenda seda iga 5–15 minuti järel.",
    },
}


def normalize_language(language):
    return language if language in LANGUAGES else DEFAULT_LANGUAGE


# --------------------------------------------------------------------- screen
SCREEN = {
    "en": {
        "tomorrow": "Tomorrow",
        "updated": "Updated {time}",
        "until": "No departures until {when}",
        "none": "No departures in the next 7 days",
        "stale": "Timetables not updated since {date}",
        "expired": "Timetable data expired {date}",
        "not_configured": "Choose a route in the settings",
        "reconfigure": "Route or stop not found in the timetable data, please choose again in the settings",
    },
    "et": {
        "tomorrow": "Homme",
        "updated": "Uuendatud {time}",
        "until": "Väljumisi pole kuni {when}",
        "none": "Järgmise 7 päeva jooksul väljumisi pole",
        "stale": "Sõiduplaanid uuendamata alates {date}",
        "expired": "Sõiduplaani andmed aegusid {date}",
        "not_configured": "Vali seadetes liin",
        "reconfigure": "Liini või peatust pole sõiduplaanis, vali seadetes uuesti",
    },
}


class ScreenText:
    """Localized labels and date formats for the e-ink screen."""

    def __init__(self, language):
        from utils.date_locale import Locale  # lazy: Babel import is slow on a Pi Zero
        self.language = normalize_language(language)
        self.strings = SCREEN[self.language]
        self.locale = Locale(self.language)

    def get(self, key, **values):
        return self.strings[key].format(**values)

    @staticmethod
    def time(dt):
        return f"{dt.hour:02d}:{dt.minute:02d}"

    @staticmethod
    def short_date(d):
        return f"{d.day}.{d.month}."

    def weekday(self, d):
        text = self.locale.weekday_long(d)
        return text[:1].upper() + text[1:]

    def separator(self, day, today):
        """Label of a day separator row: 'Tomorrow', else 'Saturday 5.12.'."""
        if (day - today).days == 1:
            return self.get("tomorrow")
        return f"{self.weekday(day)} {self.short_date(day)}"

    def until(self, dt, today):
        if dt.date() == today:
            when = self.time(dt)
        elif (dt.date() - today).days == 1:
            when = f"{self.get('tomorrow').lower()} {self.time(dt)}"
        else:
            when = f"{self.weekday(dt.date()).lower() if self.language == 'et' else self.weekday(dt.date())} {self.time(dt)}"
        return self.get("until", when=when)
