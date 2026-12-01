"""Formatter tests: format_duration, ts_to_date, ts_to_time, format_time_human."""

from datetime import datetime
from unittest.mock import patch

from inverterscout.settings.runtime import (
    estimate_battery_runtime,
    format_duration,
    format_time_human,
    ts_to_date,
    ts_to_time,
)


class TestFormatDuration:
    def test_less_than_minute(self):
        assert format_duration(0) == "less than a minute"
        assert format_duration(30) == "less than a minute"
        assert format_duration(59) == "less than a minute"

    def test_exactly_one_minute(self):
        assert format_duration(60) == "1 min"

    def test_minutes_only(self):
        assert format_duration(120) == "2 min"
        assert format_duration(45 * 60) == "45 min"

    def test_exactly_one_hour(self):
        assert format_duration(3600) == "1 h"

    def test_hours_only(self):
        assert format_duration(7200) == "2 h"

    def test_hours_and_minutes(self):
        assert format_duration(3660) == "1 h 1 min"
        assert format_duration(7260) == "2 h 1 min"
        assert format_duration(3600 + 15 * 60) == "1 h 15 min"

    def test_large_duration(self):
        # 24 hours
        assert format_duration(86400) == "24 h"
        # 25 hours 30 minutes
        assert format_duration(25 * 3600 + 30 * 60) == "25 h 30 min"


class TestTsToDate:
    def test_zero_returns_empty(self):
        assert ts_to_date(0) == ""

    def test_negative_returns_empty(self):
        assert ts_to_date(-1) == ""

    def test_valid_timestamp(self):
        # 1 Jan 2024 00:00:00 UTC
        ts = datetime(2024, 1, 15, 12, 0, 0).timestamp()
        result = ts_to_date(ts)
        assert result == "2024-01-15"


class TestTsToTime:
    def test_zero_returns_empty(self):
        assert ts_to_time(0) == ""

    def test_negative_returns_empty(self):
        assert ts_to_time(-1) == ""

    def test_valid_timestamp(self):
        ts = datetime(2024, 1, 15, 18, 30, 45).timestamp()
        result = ts_to_time(ts)
        assert result == "18:30:45"


class TestFormatTimeHuman:
    def _mock_now(self, year=2024, month=6, day=15, hour=18, minute=30):
        return datetime(year, month, day, hour, minute, 0)

    def test_today(self):
        now = self._mock_now(hour=18, minute=30)
        event_ts = datetime(2024, 6, 15, 15, 15, 0).timestamp()
        with patch("inverterscout.settings.runtime.datetime") as mock_dt:
            mock_dt.now.return_value = now
            mock_dt.fromtimestamp = datetime.fromtimestamp
            result = format_time_human(event_ts)
        assert "today at 15:15" in result
        assert "3 h 15 min ago" in result

    def test_yesterday(self):
        now = self._mock_now(hour=10, minute=0)
        event_ts = datetime(2024, 6, 14, 22, 0, 0).timestamp()
        with patch("inverterscout.settings.runtime.datetime") as mock_dt:
            mock_dt.now.return_value = now
            mock_dt.fromtimestamp = datetime.fromtimestamp
            result = format_time_human(event_ts)
        assert "yesterday at 22:00" in result

    def test_day_before_yesterday(self):
        now = self._mock_now(hour=10, minute=0)
        event_ts = datetime(2024, 6, 13, 8, 0, 0).timestamp()
        with patch("inverterscout.settings.runtime.datetime") as mock_dt:
            mock_dt.now.return_value = now
            mock_dt.fromtimestamp = datetime.fromtimestamp
            result = format_time_human(event_ts)
        assert "2024-06-13 08:00" in result

    def test_older_date(self):
        now = self._mock_now(hour=10, minute=0)
        event_ts = datetime(2024, 6, 10, 14, 0, 0).timestamp()
        with patch("inverterscout.settings.runtime.datetime") as mock_dt:
            mock_dt.now.return_value = now
            mock_dt.fromtimestamp = datetime.fromtimestamp
            result = format_time_human(event_ts)
        assert "2024-06-10 14:00" in result

    def test_just_now(self):
        now = self._mock_now(hour=18, minute=30)
        event_ts = datetime(2024, 6, 15, 18, 30, 0).timestamp()
        with patch("inverterscout.settings.runtime.datetime") as mock_dt:
            mock_dt.now.return_value = now
            mock_dt.fromtimestamp = datetime.fromtimestamp
            result = format_time_human(event_ts)
        assert "just now" in result

    def test_just_now_under_30_sec(self):
        """20 seconds ago - still 'just now'."""
        now = datetime(2024, 6, 15, 18, 30, 20)
        event_ts = datetime(2024, 6, 15, 18, 30, 0).timestamp()
        with patch("inverterscout.settings.runtime.datetime") as mock_dt:
            mock_dt.now.return_value = now
            mock_dt.fromtimestamp = datetime.fromtimestamp
            result = format_time_human(event_ts)
        assert "just now" in result

    def test_less_than_minute_30_to_59_sec(self):
        """30-59 sec - 'less than a minute ago'."""
        for sec in (30, 45, 59):
            now = datetime(2024, 6, 15, 18, 30, sec)
            event_ts = datetime(2024, 6, 15, 18, 30, 0).timestamp()
            with patch("inverterscout.settings.runtime.datetime") as mock_dt:
                mock_dt.now.return_value = now
                mock_dt.fromtimestamp = datetime.fromtimestamp
                result = format_time_human(event_ts)
            assert "less than a minute ago" in result, f"sec={sec}: {result}"

    def test_one_minute_at_60_sec(self):
        """60 sec - '1 minute ago'."""
        now = datetime(2024, 6, 15, 18, 31, 0)
        event_ts = datetime(2024, 6, 15, 18, 30, 0).timestamp()
        with patch("inverterscout.settings.runtime.datetime") as mock_dt:
            mock_dt.now.return_value = now
            mock_dt.fromtimestamp = datetime.fromtimestamp
            result = format_time_human(event_ts)
        assert "1 min ago" in result

    def test_minutes_ago(self):
        now = self._mock_now(hour=18, minute=30)
        event_ts = datetime(2024, 6, 15, 18, 10, 0).timestamp()
        with patch("inverterscout.settings.runtime.datetime") as mock_dt:
            mock_dt.now.return_value = now
            mock_dt.fromtimestamp = datetime.fromtimestamp
            result = format_time_human(event_ts)
        assert "20 min ago" in result

    def test_hours_ago_no_minutes(self):
        now = self._mock_now(hour=18, minute=0)
        event_ts = datetime(2024, 6, 15, 16, 0, 0).timestamp()
        with patch("inverterscout.settings.runtime.datetime") as mock_dt:
            mock_dt.now.return_value = now
            mock_dt.fromtimestamp = datetime.fromtimestamp
            result = format_time_human(event_ts)
        assert "2 h 0 min ago" in result


class TestEstimateBatteryRuntime:
    """estimate_battery_runtime: time left until the inverter cut-off SOC.

    Legacy scenarios pass ``soc_at_grid_lost=100`` explicitly: with a known 100% start
    and no learned house rate the model must give exactly the old numbers.
    """

    # No learned house rate, classic 10% cut-off: pure observed-rate behaviour.
    OBSERVED_ONLY = {"floor_soc": 10, "house_rate_pct_h": None, "blend_tau_hours": 3.0}

    def _mock_now(self, year=2024, month=6, day=15, hour=18, minute=0):
        return datetime(year, month, day, hour, minute, 0)

    def _estimate(self, now, *args, **kwargs):
        kwargs.setdefault("params", self.OBSERVED_ONLY)
        with patch("inverterscout.settings.runtime.datetime") as mock_dt:
            mock_dt.now.return_value = now
            mock_dt.fromtimestamp = datetime.fromtimestamp
            return estimate_battery_runtime(*args, **kwargs)

    def test_normal_discharge(self):
        """Start 100%, 70% after 2 h (15%/h) → 60% to 10% → 4 hours."""
        now = self._mock_now(hour=20, minute=0)
        grid_lost = datetime(2024, 6, 15, 18, 0, 0).timestamp()
        result = self._estimate(now, 70, grid_lost, soc_at_grid_lost=100)
        assert result is not None
        assert result["remaining_sec"] == 14400  # 4 hours
        assert "4 h" in result["remaining_text"]
        assert "at 00:00" in result["depletion_time_text"]

    def test_slow_discharge(self):
        """Start 100%, 50% after 5 h (10%/h) → 40% to 10% → 4 hours."""
        now = self._mock_now(hour=23, minute=0)
        grid_lost = datetime(2024, 6, 15, 18, 0, 0).timestamp()
        result = self._estimate(now, 50, grid_lost, soc_at_grid_lost=100)
        assert result is not None
        assert result["remaining_sec"] == 14400  # 4 hours
        assert "tomorrow at 03:00" in result["depletion_time_text"]

    def test_no_drop_and_no_house_rate_returns_none(self):
        """Still at the start SOC and nothing learned yet: nothing to base a rate on."""
        now = self._mock_now()
        grid_lost = datetime(2024, 6, 15, 17, 0, 0).timestamp()
        assert self._estimate(now, 100, grid_lost, soc_at_grid_lost=100) is None

    def test_soc_at_floor_returns_none(self):
        """SOC at the cut-off already."""
        now = self._mock_now()
        grid_lost = datetime(2024, 6, 15, 17, 0, 0).timestamp()
        assert self._estimate(now, 10, grid_lost, soc_at_grid_lost=100) is None

    def test_soc_below_floor_returns_none(self):
        now = self._mock_now()
        grid_lost = datetime(2024, 6, 15, 17, 0, 0).timestamp()
        assert self._estimate(now, 5, grid_lost, soc_at_grid_lost=100) is None

    def test_grid_lost_time_zero_returns_none(self):
        """grid_lost_time=0 - it is unknown when the grid was lost."""
        assert estimate_battery_runtime(70, 0, params=self.OBSERVED_ONLY) is None

    def test_grid_lost_time_negative_returns_none(self):
        assert estimate_battery_runtime(70, -1, params=self.OBSERVED_ONLY) is None

    def test_too_little_time_without_house_rate_returns_none(self):
        """One minute in, no learned rate: integer SOC steps are too coarse to guess."""
        now = self._mock_now(hour=18, minute=1)
        grid_lost = datetime(2024, 6, 15, 18, 0, 0).timestamp()
        assert self._estimate(now, 95, grid_lost, soc_at_grid_lost=100) is None

    def test_depletion_today(self):
        """Start 100%, 90% after 1 h → 80% to 10% at 10%/h → 22:00 today."""
        now = self._mock_now(hour=14, minute=0)
        grid_lost = datetime(2024, 6, 15, 13, 0, 0).timestamp()
        result = self._estimate(now, 90, grid_lost, soc_at_grid_lost=100)
        assert result is not None
        assert "today at 22:00" in result["depletion_time_text"]

    def test_depletion_tomorrow(self):
        """Start 100%, 90% after 2 h → 80% to 10% at 5%/h → tomorrow 14:00."""
        now = self._mock_now(hour=22, minute=0)
        grid_lost = datetime(2024, 6, 15, 20, 0, 0).timestamp()
        result = self._estimate(now, 90, grid_lost, soc_at_grid_lost=100)
        assert result is not None
        assert "tomorrow at 14:00" in result["depletion_time_text"]

    def test_remaining_text_format(self):
        """Start 100%, 80% after 1 h → 70% to 10% at 20%/h → 3.5 hours."""
        now = self._mock_now(hour=19, minute=0)
        grid_lost = datetime(2024, 6, 15, 18, 0, 0).timestamp()
        result = self._estimate(now, 80, grid_lost, soc_at_grid_lost=100)
        assert result is not None
        assert result["remaining_sec"] == 12600  # 3.5 hours = 12600 sec
        assert "3 h 30 min" in result["remaining_text"]

    def test_with_generator_uses_baseline(self):
        """Grid lost 18:00 at 100%; 80% at 19:00 (20%/h) when the generator started.

        At 20:00 the battery is back at 90%; "as if the generator stopped now":
        90% to 10% at 20%/h → 4 hours.
        """
        now = datetime(2024, 6, 15, 20, 0, 0)
        grid_lost = datetime(2024, 6, 15, 18, 0, 0).timestamp()
        pre_gen_time = datetime(2024, 6, 15, 19, 0, 0).timestamp()
        result = self._estimate(
            now,
            90,
            grid_lost,
            generator_on=True,
            pre_gen_soc=80,
            pre_gen_time=pre_gen_time,
            soc_at_grid_lost=100,
        )
        assert result is not None
        assert result["remaining_sec"] == 4 * 3600

    def test_with_generator_no_baseline_returns_none(self):
        """The generator is running but no battery-only baseline exists yet."""
        now = datetime(2024, 6, 15, 19, 0, 0)
        grid_lost = datetime(2024, 6, 15, 18, 0, 0).timestamp()
        result = self._estimate(
            now,
            85,
            grid_lost,
            generator_on=True,
            pre_gen_soc=0,
            pre_gen_time=0,
            soc_at_grid_lost=100,
        )
        assert result is None

    def test_with_generator_baseline_too_short_returns_none(self):
        """Baseline of one minute and no learned rate - not enough data."""
        now = datetime(2024, 6, 15, 19, 0, 0)
        grid_lost = datetime(2024, 6, 15, 18, 0, 0).timestamp()
        pre_gen_time = datetime(2024, 6, 15, 18, 1, 0).timestamp()
        result = self._estimate(
            now,
            85,
            grid_lost,
            generator_on=True,
            pre_gen_soc=98,
            pre_gen_time=pre_gen_time,
            soc_at_grid_lost=100,
        )
        assert result is None

    def test_without_generator_ignores_baseline(self):
        """When generator_on=False, baseline parameters are not used."""
        now = self._mock_now(hour=20, minute=0)
        grid_lost = datetime(2024, 6, 15, 18, 0, 0).timestamp()
        pre_gen_time = datetime(2024, 6, 15, 17, 0, 0).timestamp()  # invalid: before grid_lost
        result = self._estimate(
            now,
            70,
            grid_lost,
            generator_on=False,
            pre_gen_soc=99,
            pre_gen_time=pre_gen_time,
            soc_at_grid_lost=100,
        )
        assert result is not None
        assert result["remaining_sec"] == 14400  # the same 4h from test_normal_discharge

    # ── New model behaviour ────────────────────────────────────────────────

    HOUSE = {"floor_soc": 13, "house_rate_pct_h": 6.0, "blend_tau_hours": 3.0}

    def test_real_start_soc_is_used_not_100(self):
        """Grid lost at 82% (not 100%): 76% after 1 h is 6%/h, not 24%/h.

        The old code assumed a 100% start and would have said ~2.75 h here.
        """
        now = self._mock_now(hour=19, minute=0)
        grid_lost = datetime(2024, 6, 15, 18, 0, 0).timestamp()
        result = self._estimate(now, 76, grid_lost, soc_at_grid_lost=82)
        assert result is not None
        assert result["remaining_sec"] == 11 * 3600  # (76-10)/6 = 11 h

    def test_blend_of_house_rate_and_observed(self):
        """Start 99%, 96% after 1 h, house 6%/h, tau 3 h → rate (3+18)/4 = 5.25%/h."""
        now = self._mock_now(hour=19, minute=0)
        grid_lost = datetime(2024, 6, 15, 18, 0, 0).timestamp()
        result = self._estimate(now, 96, grid_lost, soc_at_grid_lost=99, params=self.HOUSE)
        assert result is not None
        assert result["remaining_sec"] == int((96 - 13) / 5.25 * 3600)

    def test_estimate_available_right_after_grid_loss_with_house_rate(self):
        """With a learned rate the forecast exists from the first minute, even at 100%."""
        now = self._mock_now(hour=18, minute=1)
        grid_lost = datetime(2024, 6, 15, 18, 0, 0).timestamp()
        result = self._estimate(now, 100, grid_lost, soc_at_grid_lost=100, params=self.HOUSE)
        assert result is not None
        # elapsed 1 min, no drop: rate = 6*3/(3+1/60) ≈ 5.967 %/h → 87/5.967 h
        expected = int((100 - 13) / (6.0 * 3.0 / (3.0 + 1 / 60)) * 3600)
        assert result["remaining_sec"] == expected

    def test_unknown_start_uses_house_rate_only(self):
        """Outage started before this version: start SOC unknown, house rate only."""
        now = self._mock_now(hour=20, minute=0)
        grid_lost = datetime(2024, 6, 15, 18, 0, 0).timestamp()
        result = self._estimate(now, 73, grid_lost, soc_at_grid_lost=0, params=self.HOUSE)
        assert result is not None
        assert result["remaining_sec"] == 10 * 3600  # (73-13)/6

    def test_unknown_start_and_no_house_rate_returns_none(self):
        """Never assume a 100% start again."""
        now = self._mock_now(hour=20, minute=0)
        grid_lost = datetime(2024, 6, 15, 18, 0, 0).timestamp()
        assert self._estimate(now, 70, grid_lost, soc_at_grid_lost=0) is None

    def test_floor_13_is_respected(self):
        now = self._mock_now(hour=20, minute=0)
        grid_lost = datetime(2024, 6, 15, 18, 0, 0).timestamp()
        assert self._estimate(now, 13, grid_lost, soc_at_grid_lost=99, params=self.HOUSE) is None
        result = self._estimate(now, 25, grid_lost, soc_at_grid_lost=0, params=self.HOUSE)
        assert result["remaining_sec"] == 2 * 3600  # (25-13)/6

    def test_long_outage_follows_observed_rate(self):
        """After 12 h the observed rate dominates: 99%→39% in 12 h (5%/h) vs house 6%/h."""
        now = datetime(2024, 6, 16, 6, 0, 0)
        grid_lost = datetime(2024, 6, 15, 18, 0, 0).timestamp()
        result = self._estimate(now, 39, grid_lost, soc_at_grid_lost=99, params=self.HOUSE)
        rate = (60 + 6.0 * 3.0) / (12 + 3.0)  # 5.2 %/h
        assert result["remaining_sec"] == int((39 - 13) / rate * 3600)

    def test_uses_stored_parameters_by_default(self):
        """Without explicit params the stored ``runtime.forecast`` record is used."""
        from inverterscout.settings import forecast

        forecast.save_params({"floor_soc": 13, "house_rate_pct_h": 6.0})
        try:
            now = self._mock_now(hour=20, minute=0)
            grid_lost = datetime(2024, 6, 15, 18, 0, 0).timestamp()
            with patch("inverterscout.settings.runtime.datetime") as mock_dt:
                mock_dt.now.return_value = now
                mock_dt.fromtimestamp = datetime.fromtimestamp
                result = estimate_battery_runtime(73, grid_lost)
            assert result["remaining_sec"] == 10 * 3600
        finally:
            forecast._store().delete(forecast.RECORD)
