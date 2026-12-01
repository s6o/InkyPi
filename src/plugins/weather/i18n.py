"""Translations for the weather plugin.

Parsers keep emitting the English labels (the renderer also uses them as keys,
e.g. "Wind" draws the direction arrow); they are translated when drawn.
Dates are localized with Babel through utils.date_locale.Locale.
"""

from utils.date_locale import Locale

DEFAULT_LANGUAGE = "en"

LANGUAGES = {
    "en": "English (US)",
    "et": "Estonian",
}

# CLDR pattern for the header date, with a strftime fallback when Babel is missing.
HEADER_DATE_PATTERNS = {
    "en": "EEEE, MMMM dd",
    "et": "EEEE, d. MMMM",
}

STRINGS = {
    "et": {
        "Sunrise": "Päikesetõus",
        "Sunset": "Päikeseloojang",
        "Wind": "Tuul",
        "Humidity": "Niiskus",
        "Pressure": "Õhurõhk",
        "UV Index": "UV-indeks",
        "Visibility": "Nähtavus",
        "Air Quality": "Õhukvaliteet",
        "Feels Like": "Tajutav",
        "Last refresh": "Uuendatud",
    },
}


def normalize_language(language):
    return language if language in LANGUAGES else DEFAULT_LANGUAGE


def translate(text, language):
    return STRINGS.get(language, {}).get(text, text)


class WeatherLocale(Locale):
    """Date formatting for the weather plugin in the selected language."""

    def __init__(self, language=None):
        self.language = normalize_language(language)
        super().__init__(self.language)

    def header_date(self, d):
        pattern = HEADER_DATE_PATTERNS.get(self.language, HEADER_DATE_PATTERNS[DEFAULT_LANGUAGE])
        text = self.pattern(d, pattern, "%A, %B %d")
        return text[:1].upper() + text[1:]

    def forecast_day(self, d):
        return self.weekday_short(d)
