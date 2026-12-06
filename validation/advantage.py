"""Does the optimiser's advantage over rules grow once exposure and reserve enter the objective?

This tests the report's hypothesis. It is a hypothesis, so the script reports whatever it finds.

For each objective setting the script runs:

* every rule-based baseline over a grid of its own parameters, and keeps the one with the
  lowest objective *with hindsight* (the most generous treatment of the rules);
* the receding-horizon MILP (24 h horizon, 1 h commit) that learns of each silent window only
  at its notice time, which is the same information the rules use to pre-charge;
* the one-shot MILP with perfect information, as an upper bound on what optimisation can do.

Every schedule is scored with the same objective: fuel cost + lambda x exposure + start and
battery costs + penalties (unserved energy, reserve shortfall, low load), with fuel from the
published curve.

Usage: ``uv run python validation/advantage.py`` (about 2 to 4 minutes). Writes
validation/results/advantage.json and .md.
"""

from __future__ import annotations

import dataclasses
import json
import sys
import time
from pathlib import Path

import numpy as np

from hushgrid import (
    call_pattern,
    dispatch,
    evaluate,
    load_following,
    load_site,
    objective_value,
    run_mpc,
    sandia_dlc,
)

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def rule_grid():
    """Rule parameters to tune. ``S_L`` above ``soc_min`` is a reserve-aware rule: the operator
    raises the low-SOC threshold so the battery holds energy back."""
    for v in ("defer", "substitute"):
        for sl in (None, 0.4, 0.6):
            for sp in (0.8, 0.9, 1.0):
                if sl is not None and sp <= sl:
                    continue
                yield (f"sandia_dlc[{v}, S_L={sl or 'soc_min'}, S_P={sp}]",
                       lambda s, path=None, v=v, sl=sl, sp=sp: sandia_dlc(
                           s, path, variant=v, s_low=sl, s_prescribed=sp))
    for start in (0, 6, 10, 12, 17, 20):
        for dur in (4, 6, 8):
            for sl, sr in ((None, 0.5), (0.4, 0.7), (0.6, 0.85)):
                yield (f"call[{start:02d}:00, {dur} h, S_low={sl or 'default'}]",
                       lambda s, path=None, a=start, b=dur, sl=sl, sr=sr: call_pattern(
                           s, path, blocks=[(float(a), float(b))], s_low=sl, s_restart=sr))
    yield "load_following", load_following


def score(site, sched, lam):
    m = evaluate(site, sched)
    m["_fuel_cost"] = site.costs.fuel_per_l * m["fuel_l"]
    return objective_value(site, sched, m, lam), m


def setting_site(base, lam, reserve_h, threat):
    s = base.with_overrides(costs=dataclasses.replace(base.costs, lambda_exposure=lam))
    rs = dataclasses.replace(base.reserve, enabled=reserve_h > 0, hours=reserve_h or None,
                             probability=1.0, method="quantile")
    s = s.with_overrides(reserve=rs)
    if not threat:
        s = s.with_overrides(threat=dataclasses.replace(base.threat, windows=()))
    return s


def row(name, j, m, lam=None):
    core = None if lam is None else (m["_fuel_cost"] + lam * m["exposure"])
    return {"method": name, "objective": j, "fuel_plus_exposure_cost": core, "fuel_l": m["fuel_l"], "exposure": m["exposure"],
            "run_h": m["generator_run_h"], "silent_h": m["silent_h"],
            "reserve_shortfall_h": m["reserve_shortfall_h"], "unserved_kwh": m["unserved_kwh"],
            "low_load_h": m["low_load_h"]}


def run_setting(site, lam):
    rules = []
    for name, fn in rule_grid():
        j, m = score(site, fn(site), lam)
        rules.append(row(name, j, m, lam))
    best = min(rules, key=lambda r: r["objective"])
    t0 = time.perf_counter()
    mpc = run_mpc(site, horizon_h=24, commit_h=1, lam=lam, mip_rel_gap=1e-3)
    t_mpc = time.perf_counter() - t0
    j_mpc, m_mpc = score(site, mpc, lam)
    one = dispatch(site, lam=lam, mip_rel_gap=1e-3)
    j_one, m_one = score(site, one, lam)
    return {
        "best_rule": best,
        "mpc": row("mpc (notice-limited)", j_mpc, m_mpc, lam),
        "oneshot": row("milp (perfect information)", j_one, m_one, lam),
        "oneshot_gap": one.mip_gap,
        "mpc_max_gap": mpc.mip_gap,
        "mpc_seconds": t_mpc,
        "advantage_mpc_pct": 100 * (best["objective"] - j_mpc) / best["objective"],
        "advantage_oneshot_pct": 100 * (best["objective"] - j_one) / best["objective"],
        "core_advantage_mpc_pct": 100 * (best["fuel_plus_exposure_cost"]
                                         - m_mpc["_fuel_cost"] - lam * m_mpc["exposure"])
        / best["fuel_plus_exposure_cost"],
    }


def markov_study(seeds=(1, 2, 3, 4, 5)):
    """Markov threat: rules tuned on the seed average vs MPC, per seed."""
    site = load_site(ROOT / "examples" / "forward_site_markov.yaml")
    lam = site.costs.lambda_exposure
    paths = {sd: site.threat.sample_path(site.n, site.dt_h, seed=sd) for sd in seeds}
    rule_scores = {}
    for name, fn in rule_grid():
        js = [score(site, fn_s, lam)[0] for fn_s in (fn_on(fn, site, paths[sd]) for sd in seeds)]
        rule_scores[name] = float(np.mean(js))
    best_name = min(rule_scores, key=rule_scores.get)
    best_fn = dict(rule_grid())[best_name]
    out = []
    for sd in seeds:
        jr, mr = score(site, fn_on(best_fn, site, paths[sd]), lam)
        mpc = run_mpc(site, horizon_h=24, commit_h=1, threat_path=paths[sd], mip_rel_gap=1e-3)
        jm, mm = score(site, mpc, lam)
        out.append({"seed": sd, "silent_h": int(sum(site.threat.states[s].silent
                                                    for s in paths[sd])),
                    "rule": row(best_name, jr, mr, lam), "mpc": row("mpc", jm, mm, lam),
                    "advantage_pct": 100 * (jr - jm) / jr})
    return {"best_rule": best_name, "per_seed": out,
            "mean_advantage_pct": float(np.mean([o["advantage_pct"] for o in out]))}


def fn_on(fn, site, path):
    return fn(site, path=path)


def main() -> int:
    base = load_site(ROOT / "examples" / "forward_site.yaml")
    settings = [
        ("1. fuel only (no windows, no reserve)", 0.0, 0.0, False),
        ("2. fuel + silent windows", 0.0, 0.0, True),
    ]
    for lam in (1.0, 3.0, 10.0):
        settings.append((f"3. fuel + windows + exposure, lambda {lam:g}", lam, 0.0, True))
    settings.append(("4. fuel + windows + 4 h reserve", 0.0, 4.0, True))
    for lam in (3.0, 10.0):
        settings.append((f"5. fuel + windows + 4 h reserve + exposure, lambda {lam:g}", lam,
                         4.0, True))
    results = []
    for label, lam, res_h, threat in settings:
        site = setting_site(base, lam, res_h, threat)
        r = run_setting(site, lam)
        r.update(label=label, lam=lam, reserve_h=res_h, threat=threat)
        results.append(r)
        print(f"{label}: best rule {r['best_rule']['method']} J={r['best_rule']['objective']:.1f};"
              f" mpc J={r['mpc']['objective']:.1f} ({r['advantage_mpc_pct']:.1f} %); one-shot "
              f"J={r['oneshot']['objective']:.1f} ({r['advantage_oneshot_pct']:.1f} %)",
              flush=True)
    mk = markov_study()
    print(f"markov: best rule {mk['best_rule']}, mean MPC advantage "
          f"{mk['mean_advantage_pct']:.1f} %", flush=True)
    (HERE / "results").mkdir(exist_ok=True)
    (HERE / "results" / "advantage.json").write_text(
        json.dumps({"settings": results, "markov": mk}, indent=2, default=float) + "\n")
    (HERE / "results" / "advantage.md").write_text(markdown(results, mk))
    print(markdown(results, mk))
    return 0


def markdown(results, mk) -> str:
    lines = [
        ("| Objective | Best rule (tuned with hindsight) | Rule J | MPC J | MPC advantage | "
        "One-shot J | One-shot advantage | MPC advantage on fuel + lambda x exposure only |"),
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        lines.append(
            f"| {r['label']} | {r['best_rule']['method']} | {r['best_rule']['objective']:,.0f} | "
            f"{r['mpc']['objective']:,.0f} | {r['advantage_mpc_pct']:.1f} % | "
            f"{r['oneshot']['objective']:,.0f} | {r['advantage_oneshot_pct']:.1f} % | "
            f"{r['core_advantage_mpc_pct']:.1f} % |")
    lines += ["", ("| Objective | Method | Fuel (L) | Exposure | Run (set-h) | Silent h | "
              "Reserve shortfall h | Unserved kWh |"), "|---|---|---|---|---|---|---|---|"]
    for r in results:
        for k in ("best_rule", "mpc", "oneshot"):
            x = r[k]
            lines.append(
                f"| {r['label']} | {x['method']} | {x['fuel_l']:,.0f} | {x['exposure']:,.1f} | "
                f"{x['run_h']:.0f} | {x['silent_h']:.0f} | {x['reserve_shortfall_h']:.0f} | "
                f"{x['unserved_kwh']:.1f} |")
    lines += ["", (f"Markov threat (examples/forward_site_markov.yaml, lambda 3, reserve p = 0.8): "
              f"best rule on the seed average is {mk['best_rule']}."), "",
              ("| Seed | Silent h | Rule J | MPC J | MPC advantage | Rule fuel (L) | MPC fuel (L) | "
              "Rule exposure | MPC exposure | Rule reserve shortfall h | MPC reserve shortfall h | "
              "Rule unserved kWh | MPC unserved kWh |"),
              "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for o in mk["per_seed"]:
        a, b = o["rule"], o["mpc"]
        lines.append(f"| {o['seed']} | {o['silent_h']} | {a['objective']:,.0f} | "
                     f"{b['objective']:,.0f} | {o['advantage_pct']:.1f} % | {a['fuel_l']:,.0f} | "
                     f"{b['fuel_l']:,.0f} | {a['exposure']:,.1f} | {b['exposure']:,.1f} | "
                     f"{a['reserve_shortfall_h']:.0f} | {b['reserve_shortfall_h']:.0f} | "
                     f"{a['unserved_kwh']:.1f} | {b['unserved_kwh']:.1f} |")
    lines.append(f"\nMean MPC advantage over the seeds: {mk['mean_advantage_pct']:.1f} %.")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    sys.exit(main())
