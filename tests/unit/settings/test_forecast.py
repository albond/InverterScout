"""Tests for the battery runtime forecast model and its stored parameters."""

import pytest

from inverterscout.settings import forecast
from inverterscout.settings.forecast import (
    DEFAULTS,
    discharge_rate,
    learned_rate,
    validate,
)


@pytest.fixture(autouse=True)
def _clean_record():
    forecast._store().delete(forecast.RECORD)
    yield
    forecast._store().delete(forecast.RECORD)


class TestDischargeRate:
    P = {"house_rate_pct_h": 6.0, "blend_tau_hours": 3.0}

    def test_start_of_outage_is_house_rate(self):
        assert discharge_rate(99, 99, 0.0, self.P) == pytest.approx(6.0)

    def test_blend_weights_observed_by_elapsed_time(self):
        # 3% in 1 h observed, house 6%/h, tau 3 h → (3 + 18) / 4
        assert discharge_rate(96, 99, 1.0, self.P) == pytest.approx(5.25)

    def test_soc_rising_is_treated_as_no_drop(self):
        # PV or generator charged above the start SOC: never a negative drop.
        assert discharge_rate(100, 95, 2.0, self.P) == pytest.approx(6.0 * 3 / 5)

    def test_unknown_start_uses_house_rate(self):
        assert discharge_rate(70, 0, 5.0, self.P) == pytest.approx(6.0)

    def test_without_house_rate_needs_an_hour_and_three_percent(self):
        p = {"house_rate_pct_h": None, "blend_tau_hours": 3.0}
        assert discharge_rate(98, 100, 0.5, p) is None  # too early
        assert discharge_rate(99, 100, 2.0, p) is None  # drop too small
        assert discharge_rate(90, 100, 2.0, p) == pytest.approx(5.0)
        assert discharge_rate(90, 0, 2.0, p) is None  # unknown start, nothing learned


class TestLearnedRate:
    def test_first_outage_sets_the_rate(self):
        assert learned_rate(None, 99, 87, 2.0, False, 0.2) == pytest.approx(6.0)

    def test_moving_average(self):
        # previous 6.0, this outage 4.0 %/h, alpha 0.2 → 5.6
        assert learned_rate(6.0, 90, 82, 2.0, False, 0.2) == pytest.approx(5.6)

    @pytest.mark.parametrize(
        "start,end,hours,gen",
        [
            (99, 80, 3.0, True),  # generator ran: consumption unknown
            (0, 80, 3.0, False),  # start SOC unknown
            (99, 90, 1.0, False),  # shorter than 1.5 h
            (99, 97, 3.0, False),  # drop below 3%
            (99, 10, 1.5, False),  # 59 %/h: implausible reading
        ],
    )
    def test_unusable_outages_are_ignored(self, start, end, hours, gen):
        assert learned_rate(6.0, start, end, hours, gen, 0.2) is None


class TestStoredParameters:
    def test_defaults_when_nothing_stored(self):
        assert forecast.load_params() == DEFAULTS

    def test_save_merges_and_validates(self):
        forecast.save_params({"floor_soc": 13, "house_rate_pct_h": "5.85"})
        params = forecast.load_params()
        assert params["floor_soc"] == 13
        assert params["house_rate_pct_h"] == pytest.approx(5.85)
        assert params["alert_low_soc"] == 30  # untouched default

    def test_empty_house_rate_means_unset(self):
        forecast.save_params({"house_rate_pct_h": 6})
        forecast.save_params({"house_rate_pct_h": ""})
        assert forecast.load_params()["house_rate_pct_h"] is None

    def test_unknown_keys_are_dropped(self):
        forecast._store().set_json(forecast.RECORD, {"floor_soc": 13, "junk": 1})
        assert "junk" not in forecast.load_params()

    @pytest.mark.parametrize(
        "values",
        [
            {"floor_soc": 60},
            {"floor_soc": -1},
            {"house_rate_pct_h": 0.1},
            {"house_rate_pct_h": 99},
            {"house_rate_pct_h": "nan"},
            {"blend_tau_hours": 0},
            {"alert_low_soc": 0},
            {"alert_low_soc": 20, "alert_critical_soc": 20},
            {"alert_low_soc": 15, "alert_critical_soc": 30},
        ],
    )
    def test_invalid_values_are_rejected(self, values):
        with pytest.raises(ValueError):
            validate({**DEFAULTS, **values})

    def test_rejected_save_keeps_previous_values(self):
        forecast.save_params({"floor_soc": 13})
        with pytest.raises(ValueError):
            forecast.save_params({"floor_soc": 99})
        assert forecast.load_params()["floor_soc"] == 13

    def test_learn_from_outage_updates_store(self):
        forecast.save_params({"house_rate_pct_h": 6.0})
        new = forecast.learn_from_outage(90, 82, 2.0, False)
        assert new == pytest.approx(5.6)
        params = forecast.load_params()
        assert params["house_rate_pct_h"] == pytest.approx(5.6)
        assert params["learned_outages"] == 1

    def test_learn_from_unusable_outage_changes_nothing(self):
        forecast.save_params({"house_rate_pct_h": 6.0})
        assert forecast.learn_from_outage(90, 80, 2.0, True) is None
        params = forecast.load_params()
        assert params["house_rate_pct_h"] == pytest.approx(6.0)
        assert params["learned_outages"] == 0
