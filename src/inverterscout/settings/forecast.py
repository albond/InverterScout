"""Battery runtime forecast: parameters (encrypted store) and the discharge model.

Parameters live in their own record ``runtime.forecast`` so that learning the
house rate never races with the settings form, which rewrites ``settings``.

Model (backtested on 165 real outages of one house, leave-one-out):

* the SOC at the moment the grid was lost is remembered (the old estimate assumed
  100%, which made forecasts up to ~13 h too short and empty for the first minutes);
* the discharge rate blends the house's typical rate with the rate observed in this
  outage: ``(observed_drop + house_rate * tau) / (elapsed + tau)`` — early in an
  outage the typical rate dominates (integer SOC steps are too coarse), after a few
  hours the observed rate takes over;
* the typical rate is learned after every outage without a generator (exponential
  moving average), so nothing house-specific is hardcoded;
* the forecast counts down to ``floor_soc``, the SOC at which the inverter cuts off.
"""

from __future__ import annotations

import logging
import math
from typing import Any

logger = logging.getLogger(__name__)

RECORD = "runtime.forecast"

DEFAULTS: dict[str, Any] = {
    # SOC (%) at which the inverter switches the load off.
    "floor_soc": 10,
    # Typical discharge of this house in %/h; None until learned or set by the owner.
    "house_rate_pct_h": None,
    # Hours after which the observed rate weighs as much as the typical rate.
    "blend_tau_hours": 3.0,
    # Battery alert thresholds (%), each sent once per outage.
    "alert_low_soc": 30,
    "alert_critical_soc": 15,
    # Weight of the newest outage when updating the learned typical rate.
    "learn_alpha": 0.2,
    # Number of outages that contributed to the learned rate (informational).
    "learned_outages": 0,
}

# Guards for learning: shorter outages or smaller drops are too noisy with
# integer SOC readings; rates outside the range are treated as bad readings.
LEARN_MIN_HOURS = 1.5
LEARN_MIN_DROP = 3
RATE_SANE_MIN = 0.5
RATE_SANE_MAX = 50.0


def _store():
    from inverterscout.storage.encrypted import get_store

    return get_store()


def load_params() -> dict[str, Any]:
    """Stored parameters merged over defaults (unknown keys are dropped)."""
    stored = _store().get_json(RECORD, {})
    params = dict(DEFAULTS)
    if isinstance(stored, dict):
        params.update({key: value for key, value in stored.items() if key in DEFAULTS})
    return params


def validate(values: dict[str, Any]) -> dict[str, Any]:
    """Return a validated copy of user-editable values or raise ValueError."""
    clean: dict[str, Any] = {}
    if "floor_soc" in values:
        floor = int(values["floor_soc"])
        if not 0 <= floor <= 50:
            raise ValueError("floor_soc must be between 0 and 50")
        clean["floor_soc"] = floor
    if "house_rate_pct_h" in values:
        raw = values["house_rate_pct_h"]
        if raw in (None, ""):
            clean["house_rate_pct_h"] = None
        else:
            rate = float(raw)
            if not math.isfinite(rate) or not RATE_SANE_MIN <= rate <= RATE_SANE_MAX:
                raise ValueError("house_rate_pct_h out of range")
            clean["house_rate_pct_h"] = round(rate, 2)
    if "blend_tau_hours" in values:
        tau = float(values["blend_tau_hours"])
        if not math.isfinite(tau) or not 0.1 <= tau <= 48:
            raise ValueError("blend_tau_hours out of range")
        clean["blend_tau_hours"] = tau
    for key in ("alert_low_soc", "alert_critical_soc"):
        if key in values:
            soc = int(values[key])
            if not 1 <= soc <= 99:
                raise ValueError(f"{key} must be between 1 and 99")
            clean[key] = soc
    low = clean.get("alert_low_soc", values.get("alert_low_soc"))
    critical = clean.get("alert_critical_soc", values.get("alert_critical_soc"))
    if low is not None and critical is not None and int(critical) >= int(low):
        raise ValueError("alert_critical_soc must be below alert_low_soc")
    return clean


def save_params(values: dict[str, Any]) -> dict[str, Any]:
    """Validate and merge ``values`` into the stored parameters; return the result."""
    params = load_params()
    merged = dict(params)
    merged.update(values)
    params.update(validate(merged))
    stored = {key: params[key] for key in DEFAULTS}
    _store().set_json(RECORD, stored)
    return params


def discharge_rate(
    soc: float,
    soc_at_grid_lost: float,
    elapsed_hours: float,
    params: dict[str, Any],
) -> float | None:
    """Expected discharge in %/h, or None when there is not enough information."""
    house = params.get("house_rate_pct_h")
    tau = float(params.get("blend_tau_hours") or DEFAULTS["blend_tau_hours"])
    elapsed = max(0.0, elapsed_hours)
    if soc_at_grid_lost and soc_at_grid_lost > 0:
        drop = max(0.0, soc_at_grid_lost - soc)
        if house:
            return (drop + house * tau) / (elapsed + tau)
        if elapsed >= 1.0 and drop >= LEARN_MIN_DROP:
            return drop / elapsed
        return None
    # Start SOC unknown (e.g. outage began before an upgrade): typical rate only.
    return float(house) if house else None


def learned_rate(
    previous: float | None,
    soc_start: float,
    soc_end: float,
    hours: float,
    generator_used: bool,
    alpha: float,
) -> float | None:
    """New typical rate after one outage, or None if the outage is unusable."""
    if generator_used or not soc_start or soc_start <= 0 or hours < LEARN_MIN_HOURS:
        return None
    drop = soc_start - soc_end
    if drop < LEARN_MIN_DROP:
        return None
    rate = drop / hours
    if not RATE_SANE_MIN <= rate <= RATE_SANE_MAX:
        return None
    if not previous:
        return round(rate, 3)
    return round(previous * (1 - alpha) + rate * alpha, 3)


def learn_from_outage(
    soc_start: float, soc_end: float, hours: float, generator_used: bool
) -> float | None:
    """Update the stored typical rate from a finished outage. Returns the new rate."""
    params = load_params()
    new_rate = learned_rate(
        params.get("house_rate_pct_h"),
        soc_start,
        soc_end,
        hours,
        generator_used,
        float(params.get("learn_alpha") or DEFAULTS["learn_alpha"]),
    )
    if new_rate is None:
        logger.info(
            "Outage not used for learning (start=%s end=%s hours=%.2f generator=%s)",
            soc_start,
            soc_end,
            hours,
            generator_used,
        )
        return None
    stored = {key: params[key] for key in DEFAULTS}
    stored["house_rate_pct_h"] = new_rate
    stored["learned_outages"] = int(params.get("learned_outages") or 0) + 1
    _store().set_json(RECORD, stored)
    logger.info(
        "Learned house discharge rate: %.2f %%/h (outage %.1f%% in %.2f h)",
        new_rate,
        soc_start - soc_end,
        hours,
    )
    return new_rate
