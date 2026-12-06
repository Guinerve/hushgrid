"""Metrics for any schedule (optimised or rule-based), all computed the same way.

Fuel is always reported from the published fuel-curve points (``FuelCurve.rate_l_per_h``), not
from the MILP's affine fit, so optimiser and rules are compared on the same footing.
"""

from __future__ import annotations

import numpy as np

from .constants import (
    AEPI_CASUALTIES_PER_FUEL_CONVOY_FY2007,
    AEPI_CAVEAT,
    CONVOY_GAL,
    FBCF_USD_PER_GAL_RANGE,
    L_PER_GAL,
)
from .exposure import acoustic_coefficients, heat_input, heat_states, thermal_contrast
from .schedule import Schedule
from .site import Site


def _match(site: Site, sched: Schedule) -> Site:
    """The part of ``site`` that ``sched`` covers."""
    if sched.start == 0 and sched.n == site.n:
        return site
    return site.window(sched.start, sched.n)


def threat_weights(site: Site, path) -> np.ndarray:
    """Per-interval ``W = threat weight * time-of-day weight``. ``path`` is a list of state
    names or an array of already-expected threat weights."""
    tod = np.asarray(site.exposure.time_of_day_weight)[np.floor(site.hours).astype(int) % 24]
    if len(path) and isinstance(path[0], str):
        tw = np.array([site.threat.states[s].weight for s in path])
    else:
        tw = np.asarray(path, float)
    return tw * tod


def exposure_terms(site: Site, weights: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Coefficients so that ``E[t] = sum_g ac[g, t] u[g, t] + th[t] H[g, t]``.

    ``ac`` already includes ``W[t] * dt * w_ac``; ``th`` includes ``W[t] * dt * w_th * C[t]``.
    """
    ex = site.exposure
    lw = [g.source_lw_dba for g in site.generators]
    a = acoustic_coefficients(lw, site.background_dba, ex.acoustic) if lw else np.zeros((0, site.n))
    ac = a * (weights * site.dt_h * ex.acoustic.weight)[None, :]
    th = weights * site.dt_h * ex.thermal.weight * thermal_contrast(site.temperature_c, ex.thermal)
    return ac, th


def exposure_series(site: Site, sched: Schedule, path=None, h0=None) -> dict[str, np.ndarray]:
    """Per-interval exposure (total, acoustic, thermal) of a schedule on a threat path."""
    site = _match(site, sched)
    path = sched.threat if path is None else path
    w = threat_weights(site, path)
    ac, th = exposure_terms(site, w)
    tp = site.exposure.thermal
    acoustic = (ac * sched.on.T).sum(axis=0) if site.generators else np.zeros(site.n)
    thermal = np.zeros(site.n)
    for i, g in enumerate(site.generators):
        q = heat_input(sched.on[:, i], sched.p_gen[:, i] / g.rated_kw, tp)
        h_init = 0.0 if h0 is None else h0[i]
        thermal += th * heat_states(q, site.dt_h, tp.tau_h, h_init)
    return {"total": acoustic + thermal, "acoustic": acoustic, "thermal": thermal}


def evaluate(site: Site, sched: Schedule, path=None) -> dict:
    """Headline metrics. ``path`` is the realised threat path (defaults to the schedule's)."""
    site = _match(site, sched)
    dt = site.dt_h
    fuel_l = 0.0
    low_h = 0.0
    run_h = 0.0
    starts = 0
    for i, g in enumerate(site.generators):
        on = sched.on[:, i]
        p = sched.p_gen[:, i]
        fuel_l += float(np.sum(np.where(on, g.fuel_curve.rate_l_per_h(p), 0.0)) * dt)
        run_h += float(on.sum() * dt)
        low_h += float(np.sum(on & (p < site.low_load_metric_fraction * g.rated_kw - 1e-6)) * dt)
        prev = np.concatenate([[g.initial_on], on[:-1]])
        starts += int(np.sum(on & ~prev))
    gal = fuel_l / L_PER_GAL
    convoys = gal / CONVOY_GAL
    any_on = sched.on.any(axis=1) if site.generators else np.zeros(sched.n, bool)
    silent_h = float((~any_on).sum() * dt)
    ex = exposure_series(site, sched, path)
    thr = list(sched.threat if path is None else path)
    silent_req = np.array([site.threat.states[s].silent for s in thr]) if thr else np.zeros(0)
    violated = float(np.sum(silent_req & any_on) * dt) if len(silent_req) else 0.0
    soc_min = site.battery.soc_min * site.battery.energy_kwh if site.battery else 0.0
    margin = sched.soc[:-1] - soc_min - sched.reserve_required
    applies = sched.reserve_required > 1e-9
    shortfall = np.where(applies, np.maximum(-margin, 0.0), 0.0)
    throughput = float(sched.discharge.sum() * dt)
    cycles = throughput / site.battery.energy_kwh if site.battery else 0.0
    pv_total = float(sched.pv_avail.sum() * dt)
    load_e = float(sched.load.sum() * dt)
    return {
        "hours": sched.n * dt,
        "fuel_l": fuel_l,
        "fuel_gal": gal,
        "fuel_l_per_day": fuel_l / (sched.n * dt / 24.0),
        "convoys": convoys,
        "convoys_per_30d": convoys * 720.0 / (sched.n * dt),
        "aepi_casualties_fy2007": {
            k: v * convoys for k, v in AEPI_CASUALTIES_PER_FUEL_CONVOY_FY2007.items()
        },
        "fbcf_usd_range": [gal * FBCF_USD_PER_GAL_RANGE[0], gal * FBCF_USD_PER_GAL_RANGE[1]],
        "generator_run_h": run_h,
        "generator_starts": starts,
        "low_load_h": low_h,
        "silent_h": silent_h,
        "silent_fraction": silent_h / (sched.n * dt),
        "silent_required_h": float(silent_req.sum() * dt) if len(silent_req) else 0.0,
        "silent_violation_h": violated,
        "exposure": float(ex["total"].sum()),
        "exposure_acoustic": float(ex["acoustic"].sum()),
        "exposure_thermal": float(ex["thermal"].sum()),
        "reserve_required_mean_kwh": float(sched.reserve_required[applies].mean())
        if applies.any() else 0.0,
        "reserve_shortfall_h": float(np.sum(shortfall > 1e-6) * dt),
        "reserve_shortfall_max_kwh": float(shortfall.max()) if len(shortfall) else 0.0,
        "reserve_min_margin_kwh": float(margin[applies].min()) if applies.any() else None,
        "battery_throughput_kwh": throughput,
        "battery_cycles": cycles,
        "pv_available_kwh": pv_total,
        "pv_curtailed_kwh": float(sched.curtailed.sum() * dt),
        "renewable_fraction": float(sched.pv_used.sum() * dt) / load_e if load_e else 0.0,
        "unserved_kwh": float(sched.unserved.sum() * dt),
        "load_kwh": load_e,
        "aepi_caveat": AEPI_CAVEAT,
    }


def objective_value(site: Site, sched: Schedule, m: dict, lam: float) -> float:
    """The dispatch objective evaluated on a schedule, using the published fuel curve."""
    site = _match(site, sched)
    c = site.costs
    start = sum(g.start_cost for g in site.generators) and _start_cost(site, sched)
    deg = site.battery.degradation_cost_per_kwh * m["battery_throughput_kwh"] if site.battery else 0
    soc_min = site.battery.soc_min * site.battery.energy_kwh if site.battery else 0.0
    margin = sched.soc[:-1] - soc_min - sched.reserve_required
    short = np.where(sched.reserve_required > 1e-9, np.maximum(-margin, 0.0), 0.0).sum()
    return (
        c.fuel_per_l * m["fuel_l"]
        + lam * m["exposure"]
        + start
        + deg
        + c.unserved_per_kwh * m["unserved_kwh"]
        + c.reserve_shortfall_per_kwh * short
        + c.curtailment_per_kwh * m["pv_curtailed_kwh"]
        + c.low_load_per_kwh * _below_min_kwh(site, sched)
    )


def _below_min_kwh(site: Site, sched: Schedule) -> float:
    total = 0.0
    for i, g in enumerate(site.generators):
        gap = np.where(sched.on[:, i], np.maximum(g.p_min_kw - sched.p_gen[:, i], 0.0), 0.0)
        total += float(gap.sum() * site.dt_h)
    return total


def _start_cost(site: Site, sched: Schedule) -> float:
    total = 0.0
    for i, g in enumerate(site.generators):
        on = sched.on[:, i]
        prev = np.concatenate([[g.initial_on], on[:-1]])
        total += g.start_cost * float(np.sum(on & ~prev))
    return total
