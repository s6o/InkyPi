from datetime import datetime

import pytest

from src.model import Playlist, PluginInstance

class TestPlaylist:

    @pytest.mark.parametrize(
        "start,end,current,expected,priority",
        [
            # --- Non-wrapping cases 09:00 <-> 15:00 ---
            ("09:00", "15:00", "08:59", False, 360),  # just before start
            ("09:00", "15:00", "09:00", True, 360),   # exactly at start
            ("09:00", "15:00", "12:00", True, 360),   # during
            ("09:00", "15:00", "14:59", True, 360),   # just before end
            ("09:00", "15:00", "15:00", False, 360),  # exactly at end
            ("09:00", "15:00", "23:00", False, 360),  # way after
    
            # --- Wrapping cases (crossing midnight) 21:00 <-> 03:00 ---
            ("21:00", "03:00", "20:59", False, 360),  # just before start
            ("21:00", "03:00", "21:00", True, 360),   # exactly at start
            ("21:00", "03:00", "23:59", True, 360),   # before midnight
            ("21:00", "03:00", "00:00", True, 360),   # after midnight, inside
            ("21:00", "03:00", "02:59", True, 360),   # just before end
            ("21:00", "03:00", "03:00", False, 360),  # exactly at end
            ("21:00", "03:00", "11:00", False, 360),  # way after
    
            # --- Equal start and end 12:00 <-> 12:00 ---
            ("12:00", "12:00", "11:59", False, 0),
            ("12:00", "12:00", "12:00", False, 0),
            ("12:00", "12:00", "12:01", False, 0),
    
            # --- Midnight boundaries 18:00 <-> 00:00 ---
            ("18:00", "00:00", "17:59", False, 360),  # before start
            ("18:00", "00:00", "23:59", True, 360),   # before end
            ("18:00", "00:00", "00:00", False, 360),  # exactly at end
    
            # --- Midnight boundaries 00:00 <-> 06:00 ---
            ("00:00", "06:00", "00:00", True, 360),   # start at midnight
            ("00:00", "06:00", "05:59", True, 360),   # before end
            ("00:00", "06:00", "06:00", False, 360),  # exactly at end

            # --- All day 00:00 <-> 24:00 ---
            ("00:00", "24:00", "00:00", True, 1440),   # exactly at start
            ("00:00", "24:00", "10:00", True, 1440),   # during
            ("00:00", "24:00", "24:00", False, 1440),  # exactly at end
        ]
    )
    def test_is_active_and_priority(self, start, end, current, expected, priority):
        playlist = Playlist("Test Playlist", start, end)
        assert playlist.is_active(current) == expected
        assert playlist.get_priority() == priority
        

class TestPluginInstanceScheduledRefresh:

    @pytest.mark.parametrize(
        "latest,current,expected",
        [
            # Before today's 08:00, already refreshed after yesterday's 08:00: wait.
            ("2026-12-01 07:00", "2026-12-01 07:45", False),
            ("2026-11-30 09:00", "2026-12-01 07:45", False),
            # Today's 08:00 has passed since the latest refresh: refresh.
            ("2026-12-01 07:00", "2026-12-01 08:00", True),
            ("2026-11-30 09:00", "2026-12-01 08:30", True),
            # Already refreshed after today's 08:00: wait until tomorrow.
            ("2026-12-01 08:05", "2026-12-01 20:00", False),
            ("2026-12-01 08:05", "2026-12-02 07:59", False),
            ("2026-12-01 08:05", "2026-12-02 08:00", True),
            # Yesterday's 08:00 was missed entirely: refresh even before today's 08:00.
            ("2026-11-29 09:00", "2026-12-01 07:00", True),
        ],
    )
    def test_should_refresh(self, latest, current, expected):
        fmt = "%Y-%m-%d %H:%M"
        instance = PluginInstance(
            "clock", "Clock", {}, {"scheduled": "08:00"},
            latest_refresh_time=datetime.strptime(latest, fmt).isoformat(),
        )
        assert instance.should_refresh(datetime.strptime(current, fmt)) == expected

    def test_never_refreshed(self):
        instance = PluginInstance("clock", "Clock", {}, {"scheduled": "08:00"})
        assert instance.should_refresh(datetime(2026, 12, 1, 7, 0)) is True
