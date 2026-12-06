"""Command line: ``hushgrid run | pareto | baseline | modes site.yaml``."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import yaml

from . import __version__
from .baselines import BASELINES
from .dispatch import DispatchError, dispatch
from .metrics import evaluate, objective_value
from .modes import mode_table
from .mpc import run_mpc
from .pareto import DEFAULT_LAMBDAS, DEFAULT_RESERVE_H, sweep
from .report import (
    summary_md,
    try_plot,
    try_plot_pareto,
    write_csv,
    write_json,
)
from .site import load_site


def _floats(s: str | None):
    return None if s is None else [float(x) for x in s.split(",") if x.strip()]


def _optimise(site, args):
    allowed = args.allowed_modes.split(",") if getattr(args, "allowed_modes", None) else None
    if args.mpc:
        return run_mpc(site, args.horizon_h, args.commit_h, lam=args.lam, allowed_modes=allowed,
                       time_limit=args.time_limit)
    return dispatch(site, None, allowed, lam=args.lam, time_limit=args.time_limit)


def cmd_run(args) -> int:
    site = load_site(args.site)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    sched = _optimise(site, args)
    m = evaluate(site, sched)
    lam = sched.lambda_exposure
    m["objective"] = objective_value(site, sched, m, lam)
    write_csv(out / f"{site.name}.schedule.csv", sched.rows())
    write_json(out / f"{site.name}.run.json", {
        "site": site.name, "method": sched.method, "lambda": lam, "status": sched.status,
        "notes": sched.notes, "metrics": m, "modes_used": sorted(set(sched.modes)),
    })
    modes_used = ", ".join(f"`{x}`" for x in sorted(set(sched.modes)))
    md = summary_md(site, f"hushgrid run ({sched.method}, lambda {lam:g})",
                    {sched.method: m}, f"Modes used: {modes_used}.\n\nNotes: "
                    + ("; ".join(sched.notes) or "none"))
    (out / f"{site.name}.run.md").write_text(md)
    if args.plot and not try_plot(out / f"{site.name}.run.png", site, {sched.method: sched}):
        print("matplotlib not installed; no plot (install the 'plot' extra)", file=sys.stderr)
    print(md)
    return 0


def cmd_baseline(args) -> int:
    site = load_site(args.site)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    which = list(BASELINES) if args.which == "all" else args.which.split(",")
    results, scheds = {}, {}
    lam = site.costs.lambda_exposure if args.lam is None else args.lam
    for name in which:
        if name not in BASELINES:
            raise ValueError(f"unknown baseline {name!r}; choose from {list(BASELINES)}")
        if name == "call_6h" and site.battery is None:
            continue
        s = BASELINES[name](site)
        scheds[name] = s
        results[name] = evaluate(site, s)
    if not args.no_optimiser:
        s = _optimise(site, args)
        scheds[s.method] = s
        results[s.method] = evaluate(site, s)
    rows = []
    for name, m in results.items():
        m["objective"] = objective_value(site, scheds[name], m, lam)
        rows.append({"method": name, **{k: v for k, v in m.items() if not isinstance(v, (dict,
                                                                                      list, str))}})
    write_csv(out / f"{site.name}.baseline.csv", rows)
    write_json(out / f"{site.name}.baseline.json", {"site": site.name, "lambda": lam,
                                                    "results": results})
    extra = (f"Objective at lambda {lam:g} (fuel cost + lambda x exposure + penalties): "
             + ", ".join(f"{k} {v['objective']:,.1f}" for k, v in results.items())
             + ".\n\n`diesel_24_7_reference` is a reference only. It inflates savings and is not"
             " a fair baseline.")
    md = summary_md(site, "hushgrid baseline comparison", results, extra)
    (out / f"{site.name}.baseline.md").write_text(md)
    if args.plot and not try_plot(out / f"{site.name}.baseline.png", site, scheds):
        print("matplotlib not installed; no plot (install the 'plot' extra)", file=sys.stderr)
    print(md)
    return 0


def cmd_pareto(args) -> int:
    site = load_site(args.site)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    lambdas = _floats(args.lambdas) or list(DEFAULT_LAMBDAS)
    probs = _floats(args.reserve_probabilities)
    hours = _floats(args.reserve_hours) or list(DEFAULT_RESERVE_H)
    rows = sweep(site, lambdas, hours, probs, time_limit=args.time_limit)
    write_csv(out / f"{site.name}.pareto.csv", rows)
    write_json(out / f"{site.name}.pareto.json", {"site": site.name, "points": rows})
    lines = [f"# hushgrid Pareto sweep: {site.name}", "",
             ("| reserve | lambda | fuel (L) | exposure | run (set-h) | silent h | "
              "reserve shortfall h | unserved kWh | Pareto |"), "|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        lines.append(
            f"| {r['reserve_kind']} {r['reserve_level']:g} | {r['lambda']:g} | {r['fuel_l']:,.0f}"
            f" | {r['exposure']:,.2f} | {r['generator_run_h']:,.1f} | {r['silent_h']:,.1f} | "
            f"{r['reserve_shortfall_h']:,.0f} | {r['unserved_kwh']:,.1f} | "
            f"{'yes' if r['pareto'] else ''} |")
    lines += ["", ("Pareto: no other point has less or equal fuel, exposure and unserved energy and "
              "a greater or equal reserve level, with one strict. Reserve shortfall hours are "
              "intervals where the battery held less than the requirement (penalised, not "
              "forbidden)."), "", ("The exposure index is illustrative and is not a detection "
              "model.")]
    md = "\n".join(lines) + "\n"
    (out / f"{site.name}.pareto.md").write_text(md)
    if args.plot and not try_plot_pareto(out / f"{site.name}.pareto.png", rows):
        print("matplotlib not installed; no plot (install the 'plot' extra)", file=sys.stderr)
    print(md)
    return 0


def cmd_modes(args) -> int:
    site = load_site(args.site)
    print(yaml.safe_dump({"modes": mode_table(site)}, sort_keys=False), end="")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="hushgrid", description=__doc__)
    ap.add_argument("--version", action="version", version=f"hushgrid {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p, optimiser=True):
        p.add_argument("site")
        p.add_argument("--out", default="hushgrid-out")
        p.add_argument("--plot", action="store_true", help="write a PNG (needs matplotlib)")
        p.add_argument("--time-limit", type=float, default=60.0, help="seconds per MILP")
        if optimiser:
            p.add_argument("--lambda", dest="lam", type=float, default=None)
            p.add_argument("--mpc", action="store_true", help="receding-horizon runner")
            p.add_argument("--horizon-h", type=float, default=24.0)
            p.add_argument("--commit-h", type=float, default=1.0)
            p.add_argument("--allowed-modes", default=None, help="comma-separated mode names")

    p = sub.add_parser("run", help="optimise and write the schedule")
    common(p)
    p.set_defaults(func=cmd_run)
    p = sub.add_parser("baseline", help="run the rule-based baselines (and the optimiser)")
    common(p)
    p.add_argument("--which", default="all")
    p.add_argument("--no-optimiser", action="store_true")
    p.set_defaults(func=cmd_baseline)
    p = sub.add_parser("pareto", help="sweep lambda and the reserve requirement")
    common(p, optimiser=False)
    p.add_argument("--lambdas", default=None)
    p.add_argument("--reserve-hours", default=None)
    p.add_argument("--reserve-probabilities", default=None)
    p.set_defaults(func=cmd_pareto)
    p = sub.add_parser("modes", help="print the Faultline-style mode table")
    p.add_argument("site")
    p.set_defaults(func=cmd_modes)
    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (ValueError, KeyError, FileNotFoundError, DispatchError) as e:
        print(f"hushgrid: error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
