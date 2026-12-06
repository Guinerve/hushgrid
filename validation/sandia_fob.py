"""Reproduce the Sandia FOB case (SAND2019-13719C, Table II) as closely as public data allow.

Usage::

    uv run python validation/sandia_fob.py              # run with the calibrated YAML
    uv run python validation/sandia_fob.py --calibrate  # refit the two load parameters first
    uv run python validation/sandia_fob.py --days 30    # shorter run (scales nothing)

Writes validation/results/sandia_fob.json and .md.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import yaml
from scipy.optimize import least_squares

from hushgrid import evaluate, run_mpc, sandia_dlc, site_from_dict

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
YAML = ROOT / "examples" / "sandia_fob.yaml"

PAPER = {
    "baseline": {"fuel_gal": 27018.19, "run_h": 8659.12, "cycles": 0.0},
    "dlc": {"fuel_gal": 26132.28, "run_h": 7082.47, "cycles": 235.35},
    "odc": {"fuel_gal": 25978.98, "run_h": 6643.50, "cycles": 290.32},
}
PAPER_RED = {"dlc": {"fuel": 3.28, "run": 18.21}, "odc": {"fuel": 3.84, "run": 23.28}}


def load_dict(days: float | None = None) -> dict:
    d = yaml.safe_load(YAML.read_text())
    if days is not None:
        d["time"]["horizon_h"] = float(days) * 24
    return d


def site_with(d: dict, base_kw: float, activity_kw: float):
    d = json.loads(json.dumps(d))
    lp = d["load"]["profile"]["synthetic"]
    lp["base_kw"], lp["activity_kw"] = float(base_kw), float(activity_kw)
    return site_from_dict(d, YAML.parent), d


def calibrate(d: dict) -> tuple[float, float]:
    """Fit ``base_kw`` and ``activity_kw`` so the Force Provider baseline (no storage) matches
    the paper's baseline fuel and TQG run time. Coarse grid, then least squares."""
    target = PAPER["baseline"]
    scale = d["time"]["horizon_h"] / 4320.0

    def resid(x):
        site, _ = site_with(d, x[0], x[1])
        m = evaluate(site, sandia_dlc(site, use_battery=False))
        return np.array([m["fuel_gal"] / (target["fuel_gal"] * scale) - 1,
                         m["generator_run_h"] / (target["run_h"] * scale) - 1])

    grid = [(b, a) for b in np.arange(30, 62, 2.0) for a in np.arange(40, 84, 4.0)]
    x0 = min(grid, key=lambda x: float(np.abs(resid(x)).sum()))
    r = least_squares(resid, x0, diff_step=0.01, bounds=([10, 0], [100, 150]))
    best = r.x if np.abs(r.fun).sum() < np.abs(resid(x0)).sum() else np.array(x0)
    return float(best[0]), float(best[1])


def pct(a, b):
    return 100.0 * (b - a) / b


METHODS = {
    "baseline": "Force Provider baseline (no storage)",
    "dlc": "DLC + 30 kWh, literal reading (battery defers a start)",
    "dlc_sub": "DLC + 30 kWh, tier re-evaluation reading (battery can replace a set)",
    "odc": "ODC + 30 kWh, MILP, piecewise fuel curve (as in the paper)",
    "odc_affine": "ODC + 30 kWh, MILP, affine fuel fit",
}
PAPER_KEY = {"baseline": "baseline", "dlc": "dlc", "dlc_sub": "dlc", "odc": "odc",
             "odc_affine": "odc"}


def run(d: dict, fast: bool = False) -> dict:
    site = site_from_dict(d, YAML.parent)
    out, secs = {}, {}
    t0 = time.perf_counter()
    out["baseline"] = evaluate(site, sandia_dlc(site, use_battery=False))
    out["dlc"] = evaluate(site, sandia_dlc(site, variant="defer"))
    out["dlc_sub"] = evaluate(site, sandia_dlc(site, variant="substitute"))
    secs["rules"] = time.perf_counter() - t0
    t0 = time.perf_counter()
    aff = site.with_overrides(fuel_model="affine")
    out["odc_affine"] = evaluate(aff, run_mpc(aff, horizon_h=30, commit_h=24, time_limit=60,
                                              mip_rel_gap=1e-3))
    secs["odc_affine"] = time.perf_counter() - t0
    if not fast:
        t0 = time.perf_counter()
        pw = site.with_overrides(fuel_model="piecewise")
        out["odc"] = evaluate(pw, run_mpc(pw, horizon_h=30, commit_h=24, time_limit=60,
                                          mip_rel_gap=3e-3))
        secs["odc"] = time.perf_counter() - t0
    res = {
        "hours": site.n * site.dt_h,
        "step_h": site.dt_h,
        "load_mean_kw": float(site.load_kw.mean()),
        "load_peak_kw": float(site.load_kw.max()),
        "load_min_kw": float(site.load_kw.min()),
        "runtime_s": secs,
        "methods": {},
    }
    for k, m in out.items():
        res["methods"][k] = {
            "fuel_gal": m["fuel_gal"],
            "run_h": m["generator_run_h"],
            "cycles": m["battery_cycles"],
            "low_load_h": m["low_load_h"],
            "starts": m["generator_starts"],
            "unserved_kwh": m["unserved_kwh"],
        }
    b = res["methods"]["baseline"]
    for k, m in res["methods"].items():
        if k != "baseline":
            m["fuel_reduction_pct"] = pct(m["fuel_gal"], b["fuel_gal"])
            m["run_reduction_pct"] = pct(m["run_h"], b["run_h"])
    return res


def markdown(res: dict, d: dict) -> str:
    lp = d["load"]["profile"]["synthetic"]
    m = res["methods"]
    scale = res["hours"] / 4320.0
    lines = [
        ("| Method | Fuel (gal) | Paper fuel (gal) | Run time (TQG-h) | Paper run time | "
        "Fuel cut | Paper fuel cut | Run-time cut | Paper run-time cut | Cycles | Paper cycles |"),
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for k, label in METHODS.items():
        if k not in m:
            continue
        p = PAPER[PAPER_KEY[k]]
        pr = PAPER_RED.get(PAPER_KEY[k])
        cut = "" if k == "baseline" else f"{m[k]['fuel_reduction_pct']:.2f} %"
        rcut = "" if k == "baseline" else f"{m[k]['run_reduction_pct']:.2f} %"
        lines.append(
            f"| {label} | {m[k]['fuel_gal']:,.0f} | {p['fuel_gal'] * scale:,.0f} | "
            f"{m[k]['run_h']:,.0f} | {p['run_h'] * scale:,.0f} | {cut} | "
            f"{'' if pr is None else format(pr['fuel'], '.2f') + ' %'} | {rcut} | "
            f"{'' if pr is None else format(pr['run'], '.2f') + ' %'} | {m[k]['cycles']:.0f} | "
            f"{p['cycles'] * scale:.0f} |")
    lines += [
        "",
        (f"Horizon {res['hours']:g} h at {res['step_h'] * 60:g} min steps. Synthetic load: mean "
        f"{res['load_mean_kw']:.1f} kW, min {res['load_min_kw']:.1f} kW, peak "
        f"{res['load_peak_kw']:.1f} kW (calibrated base_kw = {lp['base_kw']}, "
        f"activity_kw = {lp['activity_kw']}; fixed hvac_kw_per_degc = "
        f"{lp['hvac_kw_per_degc']}, noise_kw = {lp['noise_kw']}). Paper values are scaled by "
        f"{scale:.3f} when the horizon is shorter than 180 days."),
        "Set-hours below 30 % load: "
        + ", ".join(f"{k} {m[k]['low_load_h']:,.0f}" for k in m)
        + ". Unserved energy (kWh): "
        + ", ".join(f"{k} {m[k]['unserved_kwh']:.1f}" for k in m) + ".",
        "Compute time (s): " + ", ".join(f"{k} {v:.0f}" for k, v in res["runtime_s"].items())
        + ".",
    ]
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--calibrate", action="store_true")
    ap.add_argument("--days", type=float, default=None)
    ap.add_argument("--fast", action="store_true", help="skip the piecewise-fuel ODC run")
    args = ap.parse_args(argv)
    d = load_dict(args.days)
    if args.calibrate:
        b, h = calibrate(d)
        print(f"calibrated base_kw = {b:.3f}, activity_kw = {h:.3f}")
        d["load"]["profile"]["synthetic"]["base_kw"] = round(b, 3)
        d["load"]["profile"]["synthetic"]["activity_kw"] = round(h, 3)
    res = run(d, fast=args.fast)
    res["paper"] = PAPER
    res["load_params"] = d["load"]["profile"]["synthetic"]
    (HERE / "results").mkdir(exist_ok=True)
    tag = "" if args.days is None else f"_{args.days:g}d"
    (HERE / "results" / f"sandia_fob{tag}.json").write_text(json.dumps(res, indent=2,
                                                                      default=float) + "\n")
    md = markdown(res, d)
    (HERE / "results" / f"sandia_fob{tag}.md").write_text(md)
    print(md)
    return 0


if __name__ == "__main__":
    np.set_printoptions(precision=4)
    sys.exit(main())
