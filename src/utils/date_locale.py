"""Localized date names via Babel, falling back to English strftime output."""

import logging

logger = logging.getLogger(__name__)


class Locale:
    """Localized date names via Babel, falling back to English."""

    def __init__(self, language):
        self.dates = None
        self.locale = None
        try:
            from babel import Locale as BabelLocale
            import babel.dates
            self.locale = BabelLocale.parse((language or "en").replace("-", "_"))
            self.dates = babel.dates
        except Exception as e:  # babel missing or unknown locale
            logger.debug(f"Babel unavailable for '{language}', using English names: {e}")

    def _fmt(self, value, skeleton, fallback):
        if self.dates:
            try:
                return self.dates.format_skeleton(skeleton, value, locale=self.locale)
            except Exception:
                pass
        return value.strftime(fallback)

    def pattern(self, value, pattern, fallback):
        """Format with an explicit CLDR pattern; strftime fallback without Babel."""
        if self.dates:
            try:
                return self.dates.format_date(value, pattern, locale=self.locale)
            except Exception:
                pass
        return value.strftime(fallback)

    def weekday_short(self, d):
        return self.pattern(d, "EEE", "%a")

    def weekday_long(self, d):
        return self.pattern(d, "EEEE", "%A")

    def month_year(self, d):
        return self._fmt(d, "yMMMM", "%B %Y")

    def month_day(self, d):
        return self._fmt(d, "MMMMd", "%B %-d")

    def long_date(self, d):
        if self.dates:
            try:
                return self.dates.format_date(d, "long", locale=self.locale)
            except Exception:
                pass
        return d.strftime("%B %-d, %Y")

    def week_header(self, d):
        # FullCalendar: weekday short + numeric month/day, commas omitted
        return self._fmt(d, "EEEMd", "%a %-m/%-d").replace(",", "")

    def range_title(self, start, end):
        """Title for a date range (end inclusive), e.g. 'Nov 23 – 29, 2026'."""
        if self.dates:
            try:
                return self.dates.format_interval(start, end, "yMMMd", locale=self.locale)
            except Exception:
                pass
        if start.year != end.year:
            return f"{start.strftime('%b %-d, %Y')} – {end.strftime('%b %-d, %Y')}"
        if start.month != end.month:
            return f"{start.strftime('%b %-d')} – {end.strftime('%b %-d, %Y')}"
        return f"{start.strftime('%b %-d')} – {end.strftime('%-d, %Y')}"
