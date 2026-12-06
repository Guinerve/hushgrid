"""Pareto front of fuel against exposure against reserve.

The sweep varies lambda (the exposure price) and the reserve requirement (silent-period length
``T`` in hours, or the probability ``p``). Each point is one full-horizon MILP. A point is
non-dominated when no other point has fuel <= and exposure <= and reserve >= with at least one
strict inequality.
"""

from __future__ import annotations

from dataclasses import replace

from .dispatch import dispatch
from .metrics import evaluate
from .site import Site

DEFAULT_LAMBDAS = (0.0, 0.3, 1.0, 3.0, 10.0, 30.0)
DEFAULT_RESERVE_H = (0.0, 2.0, 4.0, 8.0)


def _with_reserve(site: Site, hours: float | None, prob: float | None) -> Site:
    rs = site.reserve
    if hours is not None:
        rs = replace(rs, enabled=hours > 0, hours=hours, probability=1.0, method="quantile")
    if prob is not None:
        rs = replace(rs, enabled=prob > 0, probability=prob)
    return site.with_overrides(reserve=rs)


def sweep(
    site: Site,
    lambdas=DEFAULT_LAMBDAS,
    reserve_hours=DEFAULT_RESERVE_H,
    reserve_probabilities=None,
    horizon: float | None = None,
    time_limit: float | None = 60.0,
) -> list[dict]:
    """Run the grid and return one row per point with its metrics and a ``pareto`` flag."""
    rows = []
    levels = (
        [("hours", h) for h in reserve_hours]
        if reserve_probabilities is None
        else [("probability", p) for p in reserve_probabilities]
    )
    for kind, level in levels:
        s = _with_reserve(site, level if kind == "hours" else None,
                          level if kind == "probability" else None)
        for lam in lambdas:
            sch = dispatch(s, horizon, lam=lam, time_limit=time_limit)
            m = evaluate(s, sch)
            rows.append({
                "lambda": lam,
                "reserve_kind": kind,
                "reserve_level": level,
                "fuel_l": m["fuel_l"],
                "exposure": m["exposure"],
                "exposure_acoustic": m["exposure_acoustic"],
                "exposure_thermal": m["exposure_thermal"],
                "generator_run_h": m["generator_run_h"],
                "silent_h": m["silent_h"],
                "low_load_h": m["low_load_h"],
                "reserve_required_mean_kwh": m["reserve_required_mean_kwh"],
                "reserve_shortfall_h": m["reserve_shortfall_h"],
                "unserved_kwh": m["unserved_kwh"],
                "convoys_per_30d": m["convoys_per_30d"],
                "status": sch.status,
            })
    mark_pareto(rows)
    return rows


def mark_pareto(rows: list[dict]) -> None:
    for r in rows:
        r["pareto"] = not any(_dominates(o, r) for o in rows if o is not r)


def _dominates(a: dict, b: dict, tol: float = 1e-6) -> bool:
    ge = (a["fuel_l"] <= b["fuel_l"] + tol and a["exposure"] <= b["exposure"] + tol
          and a["reserve_level"] >= b["reserve_level"] - tol
          and a["unserved_kwh"] <= b["unserved_kwh"] + tol)
    gt = (a["fuel_l"] < b["fuel_l"] - tol or a["exposure"] < b["exposure"] - tol
          or a["reserve_level"] > b["reserve_level"] + tol
          or a["unserved_kwh"] < b["unserved_kwh"] - tol)
    return ge and gt
