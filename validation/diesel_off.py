"""Diesel-off behaviour, compared at a qualitative level with King Island and NT SETuP summaries.

The published summaries (search summaries in the research notes, not full reports):

* King Island (Hydro Tasmania, KIREIP): the system runs "diesel-off" for more than 20 % of the
  year on average, including multi-day periods. It has wind as well as solar, and storage.
* NT SETuP (Power and Water): solar/diesel hybrid and diesel-off operation are business as
  usual in remote communities; "low load capable diesel engines" are being fitted to raise
  the solar share.

This script uses a civilian remote-community-style site with synthetic load and PV (no threat,
no exposure price, fuel-only objective) and checks two qualitative statements:

1. Without storage (no grid-forming battery) a set must always run, so diesel-off hours are
   zero. With a battery, diesel-off hours appear (and the script reports how they change with
   battery size).
2. Without storage, lowering the minimum load from 30 % to 10 % (a "low load capable" set)
   cuts PV curtailment and raises the solar share.

It cannot test the multi-day King Island periods, because the site has no wind and PV alone
cannot carry the nights. That difference is reported, not hidden.

Usage: ``uv run python validation/diesel_off.py`` (several minutes).
"""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import numpy as np

from hushgrid import evaluate, run_mpc, site_from_dict

HERE = Path(__file__).resolve().parent

SEASONS = {"Jan (wet)": 15, "Apr": 105, "Jul (dry)": 196, "Oct": 288}

BASE = {
    "schema_version": "0.1",
    "name": "remote-community",
    "time": {"step_h": 1.0, "horizon_h": 336.0, "start_hour": 0},
    "generators": [{
        "id": "D", "count": 2, "rated_kw": 320,
        "fuel_curve": {"units": "gal_per_h", "points": [[0.25, 1.86 * 320 / 60],
                       [0.5, 2.66 * 320 / 60], [0.75, 3.73 * 320 / 60], [1.0, 4.66 * 320 / 60]],
                       "basis": "Sandia TQG curve scaled by rating (an assumption)"},
        "min_load_fraction": 0.30, "start_cost": 5.0, "min_up_h": 1}],
    "pv": {"capacity_kw": 700, "profile": {"synthetic": {
        "kind": "pv", "latitude_deg": -12.5, "start_day_of_year": 196, "clearness": 0.8,
        "cloud_variability": 0.5, "seed": 21}}},
    "load": {"profile": {"synthetic": {
        "kind": "load", "base_kw": 150, "activity_kw": 90, "hvac_kw_per_degc": 6,
        "hvac_setpoint_c": 25, "temperature_c": "ambient", "noise_kw": 10, "seed": 9}}},
    "ambient": {"temperature_c": {"synthetic": {
        "kind": "temperature", "start_day_of_year": 196, "mean_c": 28, "seasonal_amplitude_c": 3,
        "seasonal_peak_day": 330, "diurnal_amplitude_c": 5, "noise_c": 1, "seed": 4}}},
    "costs": {"fuel_per_l": 1.5, "lambda_exposure": 0.0, "unserved_per_kwh": 50,
              "low_load_per_kwh": 20.0},
}


def build(season_day: int, battery_kwh: float, min_load: float) -> dict:
    d = copy.deepcopy(BASE)
    d["pv"]["profile"]["synthetic"]["start_day_of_year"] = season_day
    d["ambient"]["temperature_c"]["synthetic"]["start_day_of_year"] = season_day
    d["generators"][0]["min_load_fraction"] = min_load
    if battery_kwh > 0:
        d["battery"] = {"energy_kwh": battery_kwh, "power_kw": max(300.0, battery_kwh / 3),
                        "round_trip_efficiency": 0.88, "soc_min": 0.1, "soc_max": 0.95,
                        "soc_initial": 0.5}
    return d


def longest_run(mask) -> int:
    best = cur = 0
    for x in mask:
        cur = cur + 1 if x else 0
        best = max(best, cur)
    return best


def run_case(battery_kwh: float, min_load: float) -> dict:
    agg = {"hours": 0.0, "diesel_off_h": 0.0, "fuel_l": 0.0, "pv_kwh": 0.0, "curt_kwh": 0.0,
           "load_kwh": 0.0, "pv_used_kwh": 0.0, "longest_off_h": 0, "low_load_h": 0.0}
    per = {}
    for name, day in SEASONS.items():
        site = site_from_dict(build(day, battery_kwh, min_load))
        s = run_mpc(site, horizon_h=48, commit_h=24, mip_rel_gap=5e-3, time_limit=20)
        m = evaluate(site, s)
        off = ~s.on.any(axis=1)
        agg["hours"] += m["hours"]
        agg["diesel_off_h"] += float(off.sum() * site.dt_h)
        agg["fuel_l"] += m["fuel_l"]
        agg["pv_kwh"] += m["pv_available_kwh"]
        agg["curt_kwh"] += m["pv_curtailed_kwh"]
        agg["load_kwh"] += m["load_kwh"]
        agg["pv_used_kwh"] += m["pv_available_kwh"] - m["pv_curtailed_kwh"]
        agg["low_load_h"] += m["low_load_h"]
        agg["longest_off_h"] = max(agg["longest_off_h"], longest_run(off))
        per[name] = float(off.mean())
    agg["diesel_off_fraction"] = agg["diesel_off_h"] / agg["hours"]
    agg["solar_share"] = agg["pv_used_kwh"] / agg["load_kwh"]
    agg["curtailed_fraction"] = agg["curt_kwh"] / agg["pv_kwh"]
    agg["by_season_off_fraction"] = per
    return agg


def main() -> int:
    cases = []
    for bkwh in (0, 500, 1500, 3000):
        for ml in (0.30, 0.10):
            r = run_case(bkwh, ml)
            r.update(battery_kwh=bkwh, min_load=ml)
            cases.append(r)
            print(f"battery {bkwh:>5} kWh, min load {ml:.0%}: diesel-off "
                  f"{r['diesel_off_fraction']:.1%}, longest {r['longest_off_h']} h, solar share "
                  f"{r['solar_share']:.1%}, curtailed {r['curtailed_fraction']:.1%}", flush=True)
    lines = [
        ("| Battery (kWh) | Min load | Diesel-off hours | Longest diesel-off run | Solar share | "
        "PV curtailed | Fuel (L, 56 days) |"),
        "|---|---|---|---|---|---|---|",
    ]
    for r in cases:
        lines.append(f"| {r['battery_kwh']:,} | {r['min_load']:.0%} | "
                     f"{r['diesel_off_fraction']:.1%} | {r['longest_off_h']} h | "
                     f"{r['solar_share']:.1%} | {r['curtailed_fraction']:.1%} | "
                     f"{r['fuel_l']:,.0f} |")
    lines.append("")
    lines.append("Four 14-day blocks (Jan, Apr, Jul, Oct) at 12.5 S, 1 h steps, 700 kW PV, two "
                 "320 kW sets, synthetic community load (mean "
                 f"{cases[0]['load_kwh'] / cases[0]['hours']:.0f} kW). Receding horizon 48 h, "
                 "commit 24 h, perfect forecasts, fuel-only objective.")
    md = "\n".join(lines) + "\n"
    (HERE / "results").mkdir(exist_ok=True)
    (HERE / "results" / "diesel_off.json").write_text(json.dumps(cases, indent=2,
                                                                 default=float) + "\n")
    (HERE / "results" / "diesel_off.md").write_text(md)
    print(md)
    np.set_printoptions(precision=3)
    return 0


if __name__ == "__main__":
    sys.exit(main())
