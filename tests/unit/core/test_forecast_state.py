"""StateManager bookkeeping for the runtime forecast: start SOC, learning, thresholds."""

import time

import pytest
from tests.conftest import grid_ok_data, low_voltage_data, no_grid_data

from inverterscout.core.state import StateManager
from inverterscout.settings import forecast


@pytest.fixture(autouse=True)
def _clean_forecast_record():
    forecast._store().delete(forecast.RECORD)
    yield
    forecast._store().delete(forecast.RECORD)


def gen_in_outage(**overrides):
    defaults = dict(ac_input_type=1, gen_voltage=220.0, gen_frequency=50.0, gen_power=3000)
    defaults.update(overrides)
    return no_grid_data(**defaults)


async def test_grid_loss_records_start_soc(state_mgr):
    await state_mgr.process_data(grid_ok_data(soc=99))
    await state_mgr.process_data(no_grid_data(soc=99))
    assert state_mgr.grid.soc_at_grid_lost == 99
    assert state_mgr.grid.gen_during_outage is False


async def test_start_soc_is_kept_while_battery_drains(state_mgr):
    await state_mgr.process_data(grid_ok_data(soc=99))
    await state_mgr.process_data(no_grid_data(soc=99))
    await state_mgr.process_data(no_grid_data(soc=90))
    assert state_mgr.grid.soc_at_grid_lost == 99


async def test_first_read_during_outage_leaves_start_unknown(state_mgr):
    await state_mgr.process_data(no_grid_data(soc=70))
    assert state_mgr.grid.soc_at_grid_lost == 0


async def test_low_voltage_then_off_keeps_low_voltage_start(state_mgr):
    await state_mgr.process_data(grid_ok_data(soc=95))
    await state_mgr.process_data(low_voltage_data(soc=95))
    await state_mgr.process_data(no_grid_data(soc=94))
    assert state_mgr.grid.soc_at_grid_lost == 95


async def test_grid_restore_learns_house_rate(state_mgr):
    await state_mgr.process_data(grid_ok_data(soc=99))
    await state_mgr.process_data(no_grid_data(soc=99))
    state_mgr.grid.grid_lost_time = time.time() - 2 * 3600  # outage lasted 2 h
    await state_mgr.process_data(grid_ok_data(soc=87))

    params = forecast.load_params()
    assert params["house_rate_pct_h"] == pytest.approx(6.0, abs=0.01)
    assert params["learned_outages"] == 1
    assert state_mgr.grid.soc_at_grid_lost == 0  # reset for the next outage


async def test_generator_outage_is_not_learned(state_mgr):
    await state_mgr.process_data(grid_ok_data(soc=99))
    await state_mgr.process_data(no_grid_data(soc=99))
    await state_mgr.process_data(gen_in_outage(soc=95))
    assert state_mgr.grid.gen_during_outage is True
    state_mgr.grid.grid_lost_time = time.time() - 2 * 3600
    await state_mgr.process_data(grid_ok_data(soc=87))

    assert forecast.load_params()["house_rate_pct_h"] is None
    assert state_mgr.grid.gen_during_outage is False


async def test_short_outage_is_not_learned(state_mgr):
    await state_mgr.process_data(grid_ok_data(soc=99))
    await state_mgr.process_data(no_grid_data(soc=99))
    await state_mgr.process_data(grid_ok_data(soc=98))  # seconds later
    assert forecast.load_params()["house_rate_pct_h"] is None


async def test_start_soc_survives_restart(state_mgr, event_bus):
    await state_mgr.process_data(grid_ok_data(soc=99))
    await state_mgr.process_data(no_grid_data(soc=99))
    state_mgr.save_state()

    restarted = StateManager(event_bus)
    restarted.STATE_FILE = state_mgr.STATE_FILE  # same file, as after a container restart
    restarted.load_state()
    assert restarted.grid.soc_at_grid_lost == 99
    assert restarted.grid.status == "grid_off"


async def test_alert_thresholds_come_from_parameters(state_mgr, event_collector):
    forecast.save_params({"alert_low_soc": 40, "alert_critical_soc": 20})
    await state_mgr.process_data(grid_ok_data(soc=99))
    await state_mgr.process_data(no_grid_data(soc=99))
    await state_mgr.process_data(no_grid_data(soc=39))

    low = [e for e in event_collector if e.type == "battery_low"]
    assert len(low) == 1
    assert low[0].data["soc_at_grid_lost"] == 99
    assert not [e for e in event_collector if e.type == "battery_critical"]

    await state_mgr.process_data(no_grid_data(soc=20))
    critical = [e for e in event_collector if e.type == "battery_critical"]
    assert len(critical) == 1
    assert critical[0].data["soc_at_grid_lost"] == 99


async def test_default_thresholds_unchanged(state_mgr, event_collector):
    await state_mgr.process_data(grid_ok_data(soc=99))
    await state_mgr.process_data(no_grid_data(soc=99))
    await state_mgr.process_data(no_grid_data(soc=31))
    assert not [e for e in event_collector if e.type == "battery_low"]
    await state_mgr.process_data(no_grid_data(soc=30))
    assert [e for e in event_collector if e.type == "battery_low"]


async def test_every_reading_is_recorded_in_history(state_mgr, tmp_path):
    from inverterscout.core.history import PollHistory

    state_mgr.history = PollHistory(tmp_path / "history.db")
    await state_mgr.process_data(grid_ok_data(soc=99, battery_charge=500))
    await state_mgr.process_data(no_grid_data(soc=98, battery_discharge=420, eps_power=410))
    rows = state_mgr.history.rows()
    assert len(rows) == 2
    ts, soc, charge, discharge, house, pv, on_battery, generator = rows[1]
    assert (soc, discharge, on_battery, generator) == (98, 420, 1, 0)
    assert rows[0][1:3] == (99, 500)
    assert rows[0][6] == 0  # grid available


def test_history_prunes_old_rows(tmp_path):
    from inverterscout.core.history import PollHistory

    history = PollHistory(tmp_path / "h.db", retention_days=1)
    now = time.time()
    history.record(no_grid_data(soc=90), ts=now - 3 * 86400)
    history._last_prune = 0  # force a prune on the next write
    history.record(no_grid_data(soc=80), ts=now)
    assert [row[1] for row in history.rows()] == [80]


def test_history_write_failure_never_raises(tmp_path):
    from inverterscout.core.history import PollHistory

    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x")
    history = PollHistory(blocker / "h.db")  # parent is a file: cannot create
    history.record(no_grid_data(soc=80))  # must not raise
    assert history.rows() == []
