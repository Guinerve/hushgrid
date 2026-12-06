"""JSON, CSV and Markdown output, and an optional PNG plot (needs the ``plot`` extra)."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np

from .constants import AEPI_CAVEAT, SOURCES
from .schedule import Schedule
from .site import Site

EXPOSURE_LABEL = (
    "The exposure index is an illustrative, parameterised proxy (generator run time weighted by "
    "threat state, time of day and ambient conditions, with acoustic and thermal sub-terms). It "
    "is not a detection model and makes no claim about real sensors."
)


def _clean(o):
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    if isinstance(o, np.generic):
        return o.item()
    if isinstance(o, np.ndarray):
        return o.tolist()
    if isinstance(o, float):
        return round(o, 6)
    return o


def write_json(path: Path, data) -> None:
    path.write_text(json.dumps(_clean(data), indent=2) + "\n")


def write_csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        path.write_text("")
        return
    keys = list(rows[0].keys())
    for r in rows[1:]:
        for k in r:
            if k not in keys:
                keys.append(k)
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=keys)
        w.writeheader()
        for r in rows:
            w.writerow({k: _clean(r.get(k, "")) for k in keys})


METRIC_ROWS = [
    ("fuel_l", "Fuel (L, published curve)", "{:,.0f}"),
    ("convoys_per_30d", "Convoy equivalents per 30 days", "{:.4f}"),
    ("generator_run_h", "Generator run time (set-hours)", "{:,.1f}"),
    ("generator_starts", "Generator starts", "{:d}"),
    ("low_load_h", "Set-hours below the low-load threshold", "{:,.1f}"),
    ("silent_h", "Silent hours (no set running)", "{:,.1f}"),
    ("silent_violation_h", "Hours a set ran in a silent window", "{:,.1f}"),
    ("exposure", "Exposure index", "{:,.2f}"),
    ("exposure_acoustic", "  acoustic part", "{:,.2f}"),
    ("exposure_thermal", "  thermal part", "{:,.2f}"),
    ("reserve_shortfall_h", "Hours below the reserve requirement", "{:,.1f}"),
    ("battery_cycles", "Battery equivalent cycles", "{:,.1f}"),
    ("pv_curtailed_kwh", "PV curtailed (kWh)", "{:,.0f}"),
    ("renewable_fraction", "PV share of load", "{:.1%}"),
    ("unserved_kwh", "Unserved energy (kWh)", "{:,.1f}"),
]


def metrics_table(results: dict[str, dict]) -> str:
    names = list(results)
    lines = ["| Metric | " + " | ".join(names) + " |", "|---|" + "---|" * len(names)]
    for key, label, fmt in METRIC_ROWS:
        cells = []
        for nm in names:
            v = results[nm].get(key)
            cells.append("" if v is None else fmt.format(v))
        lines.append(f"| {label} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def summary_md(site: Site, title: str, results: dict[str, dict], extra: str = "") -> str:
    days = site.n * site.dt_h / 24.0
    parts = [
        f"# {title}: {site.name}",
        "",
        f"Horizon {site.n * site.dt_h:g} h ({days:g} days), step {site.dt_h:g} h. "
        f"{len(site.generators)} generator(s), PV {site.pv_capacity_kw:g} kW, "
        + (f"battery {site.battery.energy_kwh:g} kWh / {site.battery.power_kw:g} kW."
           if site.battery else "no battery."),
        "",
        metrics_table(results),
        "",
    ]
    if extra:
        parts += [extra, ""]
    parts += [
        "## Labels",
        "",
        f"* {EXPOSURE_LABEL}",
        ("* Fuel uses the published fuel-curve points by linear interpolation. "
        "Convoys use 97,818 US gal per convoy (AEPI 2009)."),
        f"* {AEPI_CAVEAT}",
        f"* Convoy source: {SOURCES['convoy']}",
    ]
    for k, v in site.bases.items():
        if v:
            parts.append(f"* {k}: {v}")
    for a in site.assumptions:
        parts.append(f"* {a}")
    return "\n".join(parts) + "\n"


def try_plot(path: Path, site: Site, schedules: dict[str, Schedule]) -> bool:
    """Write a PNG of load, generator output and SOC. Returns False if matplotlib is missing."""
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return False
    k = len(schedules)
    fig, axes = plt.subplots(k, 1, figsize=(10, 2.6 * k), sharex=True, squeeze=False)
    for ax, (name, s) in zip(axes[:, 0], schedules.items()):
        t = np.arange(s.n) * s.dt_h
        ax.step(t, s.load, where="post", label="load", color="k", lw=1)
        ax.step(t, s.p_gen.sum(axis=1), where="post", label="generators", color="tab:red")
        ax.step(t, s.pv_used, where="post", label="PV used", color="tab:orange")
        sil = np.array(s.silent)
        if sil.any():
            ax.fill_between(t, 0, s.load.max() * 1.1, where=sil, step="post", color="0.85",
                            label="silent window")
        ax2 = ax.twinx()
        ax2.plot(np.arange(s.n + 1) * s.dt_h, s.soc, color="tab:blue", lw=1, label="SOC (kWh)")
        ax.set_ylabel("kW")
        ax2.set_ylabel("kWh")
        ax.set_title(name)
        ax.legend(loc="upper left", fontsize=7)
    axes[-1, 0].set_xlabel("hours")
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)
    return True


def try_plot_pareto(path: Path, rows: list[dict]) -> bool:
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return False
    fig, ax = plt.subplots(figsize=(6, 4.5))
    levels = sorted({r["reserve_level"] for r in rows})
    for lv in levels:
        pts = sorted([r for r in rows if r["reserve_level"] == lv], key=lambda r: r["fuel_l"])
        ax.plot([r["fuel_l"] for r in pts], [r["exposure"] for r in pts], "o-",
                label=f"reserve {lv:g}")
    ax.set_xlabel("fuel (L)")
    ax.set_ylabel("exposure index (illustrative)")
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)
    return True
