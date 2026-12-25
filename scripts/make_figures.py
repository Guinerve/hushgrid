"""Regenerate every README figure from real hushgrid runs.

Usage (from the repo root):

    uv run --group figures python scripts/make_figures.py
    uv run --group figures python scripts/make_figures.py --png /some/dir   # also PNG previews

Each figure is written twice, as ``assets/<name>-light.svg`` and ``assets/<name>-dark.svg``,
for GitHub's light and dark themes. The README switches between them with ``<picture>`` and
``prefers-color-scheme``. Backgrounds are transparent. Text is drawn as paths, so every machine
renders the same glyphs (DejaVu Sans, bundled with matplotlib).

Sources of the numbers:

* The hero, the Pareto front, the pipeline counts and the exposure-proxy curves are computed
  here, by running hushgrid on ``examples/forward_site.yaml`` (about 1 to 2 minutes).
* The optimiser-advantage figure reads ``validation/results/advantage.json``, and the Sandia
  figure reads ``validation/results/sandia_fob.json``. Both files are written by the validation
  scripts (``validation/advantage.py``, 3 to 4 minutes; ``validation/sandia_fob.py``, about
  8 minutes). Pass ``--rerun`` to run both scripts first.

Nothing is typed in by hand except axis limits, colours and wording. The script prints every
number it draws, so a reviewer can compare them with the README.

The palette and sizes follow ``_owner-notes/visual-style.md`` in the parent workspace (shared by
faultline, hushgrid, boardcheck and protected-dispatch). The theme code is copied from
faultline's ``scripts/make_figures.py`` with the hushgrid accent.
"""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

from hushgrid import BASELINES, dispatch, evaluate, load_site, mode_universe, sweep
from hushgrid.dispatch import reserve_for
from hushgrid.exposure import audible_radius_m, heat_input, heat_states, level_at_db

ROOT = Path(__file__).resolve().parents[1]
EX = ROOT / "examples"
ASSETS = ROOT / "assets"
RESULTS = ROOT / "validation" / "results"

# --------------------------------------------------------------------- style

WIDTH_IN = 8.8  # 880 px at 100 dpi, the width of a GitHub README column
BASE_PT = 10.5


@dataclass(frozen=True)
class Theme:
    name: str
    ink: str  # primary text and lines
    muted: str  # secondary text, axis labels
    faint: str  # grid lines, spines
    neutral: str  # neutral data (rules, context)
    accent: str  # the repo accent (hushgrid: reddish purple)
    accent_soft: str  # accent at low weight, for fills
    fail: str  # generic fail (Okabe-Ito vermillion)
    warn: str  # generic warn (Okabe-Ito orange)
    ok: str  # pass (Okabe-Ito bluish green)
    undecided: str  # grey for "cannot decide"
    # one colour per failing rule (Okabe-Ito), shared with the other three repos
    survival: str
    sensitivity: str
    selectivity: str
    cell_text: str  # text on status-coloured cells (always dark)


LIGHT = Theme(
    name="light", ink="#1F2328", muted="#59636E", faint="#D1D9E0", neutral="#8C959F",
    accent="#CC79A7", accent_soft="#CC79A7", fail="#D55E00", warn="#E69F00", ok="#009E73",
    undecided="#B7BDC5", survival="#D55E00", sensitivity="#E69F00", selectivity="#F0E442",
    cell_text="#111111",
)
DARK = Theme(
    name="dark", ink="#E6EDF3", muted="#9198A1", faint="#3D444D", neutral="#8C959F",
    accent="#E7A6CC", accent_soft="#E7A6CC", fail="#D55E00", warn="#E69F00", ok="#009E73",
    undecided="#8C959F", survival="#D55E00", sensitivity="#E69F00", selectivity="#F0E442",
    cell_text="#111111",
)


def apply_theme(t: Theme) -> None:
    plt.rcdefaults()
    plt.rcParams.update({
        "font.family": "DejaVu Sans",
        "font.size": BASE_PT,
        "axes.titlesize": BASE_PT + 1,
        "axes.titleweight": "bold",
        "axes.titlelocation": "left",
        "axes.labelsize": BASE_PT,
        "axes.labelcolor": t.muted,
        "axes.edgecolor": t.faint,
        "axes.linewidth": 0.8,
        "axes.facecolor": "none",
        "axes.grid": True,
        "axes.axisbelow": True,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "grid.color": t.faint,
        "grid.linewidth": 0.6,
        "grid.alpha": 0.8,
        "xtick.color": t.muted,
        "ytick.color": t.muted,
        "xtick.labelsize": BASE_PT - 1,
        "ytick.labelsize": BASE_PT - 1,
        "text.color": t.ink,
        "figure.facecolor": "none",
        "savefig.facecolor": "none",
        "savefig.transparent": True,
        "svg.fonttype": "path",
        "svg.hashsalt": "hushgrid",
        "legend.frameon": False,
    })


PREVIEW_DIR: Path | None = None  # set by --png DIR, for checking the figures by eye


def save(fig, name: str, t: Theme) -> Path:
    ASSETS.mkdir(exist_ok=True)
    path = ASSETS / f"{name}-{t.name}.svg"
    fig.savefig(path, format="svg", metadata={"Date": None, "Creator": None})
    if PREVIEW_DIR is not None:
        PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
        bg = "#FFFFFF" if t.name == "light" else "#0D1117"
        fig.savefig(PREVIEW_DIR / f"{name}-{t.name}.png", dpi=100, facecolor=bg,
                    transparent=False)
    plt.close(fig)
    return path


def shade(t: Theme, light: float, dark: float) -> float:
    return light if t.name == "light" else dark


# ---------------------------------------------------------------------- data


@dataclass
class SiteRun:
    site: object
    milp: object
    rule: object
    m_milp: dict
    m_rule: dict
    reserve_floor_kwh: np.ndarray  # S_min + R[t], the energy the reserve asks for
    windows: list[tuple[float, float, str]]  # (start_h, end_h, state)
    baselines: dict[str, dict]
    pareto: list[dict]


def forward_site() -> SiteRun:
    site = load_site(EX / "forward_site.yaml")
    milp = dispatch(site)  # lambda 3 from the site file, as `hushgrid run`
    rule = BASELINES["sandia_dlc"](site)
    m_milp, m_rule = evaluate(site, milp), evaluate(site, rule)
    path = site.threat.scheduled_path(site.n, site.dt_h)
    floor = site.battery.soc_min * site.battery.energy_kwh + reserve_for(site, path)
    windows = [(w.start_h, w.start_h + w.duration_h, w.state) for w in site.threat.windows]
    names = ("sandia_dlc", "sandia_dlc_substitute", "call_6h", "load_following")
    baselines = {k: evaluate(site, BASELINES[k](site)) for k in names}
    rows = sweep(site)  # lambda 0, 0.3, 1, 3, 10, 30 x reserve 0, 2, 4, 8 h
    return SiteRun(site, milp, rule, m_milp, m_rule, floor, windows, baselines, rows)


def load_json(name: str) -> dict:
    return json.loads((RESULTS / name).read_text())


# ------------------------------------------------------------------- figures


def threat_bands(ax, windows, t: Theme, labels: bool = False, y_label: float = 0.0):
    for a, b, state in windows:
        silent = state == "emcon"
        ax.axvspan(a, b, color=t.neutral, alpha=shade(t, 0.30, 0.32) if silent
                   else shade(t, 0.12, 0.14), lw=0, zorder=0)
        if labels:
            ax.text((a + b) / 2, y_label, "silent window" if silent else "elevated threat",
                    ha="center", va="bottom", fontsize=BASE_PT - 2, color=t.muted)


def fig_hero(d: SiteRun, t: Theme):
    """Four days at the example site: the Sandia rule against the MILP."""
    s, milp, rule = d.site, d.milp, d.rule
    hrs = np.arange(s.n + 1) * s.dt_h
    fig = plt.figure(figsize=(WIDTH_IN, 4.9), layout="constrained")
    gs = fig.add_gridspec(3, 1, height_ratios=[1.05, 0.95, 1.35])
    a1 = fig.add_subplot(gs[0])
    a2 = fig.add_subplot(gs[1], sharex=a1)
    a3 = fig.add_subplot(gs[2], sharex=a1)

    def step(y):
        return np.append(y, y[-1])

    # 1. context: load and PV
    top = float(max(s.load_kw.max(), s.pv_kw.max())) * 1.32
    threat_bands(a1, d.windows, t, labels=True, y_label=top * 0.84)
    a1.fill_between(hrs, 0, step(s.pv_kw), step="post", color=t.neutral, alpha=0.28, lw=0)
    a1.step(hrs, step(s.load_kw), where="post", color=t.ink, lw=1.2)
    a1.text(1, float(s.load_kw[:24].max()) + 4, "load", color=t.ink, fontsize=BASE_PT - 1.5,
            va="bottom")
    i_pv = int(np.argmax(s.pv_kw[:24]))
    a1.text(i_pv + 0.5, float(s.pv_kw[i_pv]) * 0.45, "PV\navailable", color=t.muted,
            fontsize=BASE_PT - 2, ha="center", va="center")
    a1.set_ylim(0, top)
    a1.set_ylabel("Power (kW)")
    a1.tick_params(labelbottom=False)
    fig.suptitle(
        f"The MILP needs {d.m_milp['generator_run_h']:.0f} set-hours (rule: "
        f"{d.m_rule['generator_run_h']:.0f}) and drops below the reserve floor for "
        f"{d.m_milp['reserve_shortfall_h']:.0f} h (rule: {d.m_rule['reserve_shortfall_h']:.0f} h)",
        x=0.01, ha="left", fontsize=BASE_PT + 1, fontweight="bold", color=t.ink)

    # 2. generator run bands: sets running per interval, one lane per method
    threat_bands(a2, d.windows, t)
    n_sets = len(s.generators)
    lanes = [(1.15, rule, t.neutral, "Sandia rule (DLC)", d.m_rule),
             (0.0, milp, t.accent, "hushgrid MILP", d.m_milp)]
    for base, sch, colour, name, m in lanes:
        count = sch.on.sum(axis=1).astype(float)
        a2.fill_between(hrs, base, base + step(count) / n_sets * 0.85, step="post",
                        color=colour, lw=0, alpha=0.9)
        a2.axhline(base, color=t.faint, lw=0.6)
        a2.text(-1.2, base + 0.42, name, ha="right", va="center", fontsize=BASE_PT - 1.5,
                color=t.ink if colour == t.neutral else colour, fontweight="bold")
    a2.set_ylim(-0.08, 2.15)
    a2.set_yticks([])
    a2.grid(axis="y", visible=False)
    a2.text(0.995, 1.0, f"band height = sets running (0 to {n_sets})", transform=a2.transAxes,
            ha="right", va="bottom", fontsize=BASE_PT - 2.5, color=t.muted)
    a2.tick_params(labelbottom=False)

    # 3. battery energy and the reserve floor
    threat_bands(a3, d.windows, t)
    a3.step(hrs[:-1], d.reserve_floor_kwh, where="post", color=t.muted, lw=1.0,
            ls=(0, (3, 2)))
    a3.plot(hrs, rule.soc, color=t.neutral, lw=1.6)
    a3.plot(hrs, milp.soc, color=t.accent, lw=2.2)
    e_max = s.battery.soc_max * s.battery.energy_kwh
    a3.set_ylim(0, s.battery.energy_kwh * 1.02)
    a3.axhline(e_max, color=t.faint, lw=0.8)
    a3.text(96.5, e_max, "max", fontsize=BASE_PT - 2.5, color=t.muted, va="center")
    a3.text(0.6, 8, "dashed: reserve floor, energy for 4 h of net load", color=t.muted,
            fontsize=BASE_PT - 2.5, ha="left", va="bottom")
    for sch, colour, name in ((rule, t.neutral, "rule"), (milp, t.accent, "MILP")):
        a3.text(96.6, float(sch.soc[-1]), name, color=t.ink if colour == t.neutral else colour,
                fontsize=BASE_PT - 1.5, fontweight="bold", va="center")
    a3.set_ylabel("Battery energy (kWh)")
    a3.set_xlabel("Time (h from 00:00 on day 1, 1 h steps)")
    a3.set_xlim(0, 96)
    a3.xaxis.set_major_locator(matplotlib.ticker.MultipleLocator(12))
    return fig


def fig_pareto(d: SiteRun, t: Theme):
    rows = d.pareto
    fig, ax = plt.subplots(figsize=(WIDTH_IN, 4.2), layout="constrained")
    styles = {0.0: ("o", "-", 1.0), 2.0: ("s", (0, (4, 2)), 0.75), 4.0: ("D", (0, (1.5, 1.5)), 1.0)}
    label_pos = {}
    for level in sorted({r["reserve_level"] for r in rows}):
        pts = sorted([r for r in rows if r["reserve_level"] == level], key=lambda r: r["lambda"])
        x = [r["fuel_l"] for r in pts]
        y = [r["exposure"] for r in pts]
        if level in styles:
            mk, ls, alpha = styles[level]
            ax.plot(x, y, ls=ls, marker=mk, color=t.accent, ms=5.5, lw=1.5, alpha=alpha,
                    zorder=3)
        else:  # 8 h: more than the battery can hold
            ax.plot(x, y, ls=(0, (1, 2)), marker="x", color=t.neutral, ms=6, lw=1.0, zorder=2)
        label_pos[level] = pts
    # lambda labels on the no-reserve series
    z0 = label_pos[0.0]
    for r in z0[:3]:
        ax.annotate(f"λ {r['lambda']:g}", (r["fuel_l"], r["exposure"]), xytext=(-5, -3),
                    textcoords="offset points", fontsize=BASE_PT - 2.5, color=t.muted,
                    ha="right", va="center")
    mid = z0[4]
    ax.annotate("λ " + ", ".join(f"{r['lambda']:g}" for r in z0[3:]),
                (mid["fuel_l"], mid["exposure"]), xytext=(0, -9), textcoords="offset points",
                fontsize=BASE_PT - 2.5, color=t.muted, ha="center", va="top")
    # series labels, placed at the high-lambda end of each series
    for level, (dx, dy) in {0.0: (8, 0), 2.0: (8, 0), 4.0: (8, 0)}.items():
        r = label_pos[level][-1]
        ax.annotate(f"reserve {level:g} h", (r["fuel_l"], r["exposure"]), xytext=(dx, dy),
                    textcoords="offset points", fontsize=BASE_PT - 1.5, color=t.accent,
                    fontweight="bold", va="center")
    p8 = label_pos[8.0]
    short = [r["reserve_shortfall_h"] for r in p8]
    r8 = min(p8, key=lambda r: r["exposure"])
    ax.annotate(f"reserve 8 h: more than the battery holds;\nbelow it {min(short):.0f} to "
                f"{max(short):.0f} of 96 h", (r8["fuel_l"], r8["exposure"]), xytext=(-8, -26),
                textcoords="offset points", fontsize=BASE_PT - 2, color=t.muted, ha="right",
                arrowprops={"arrowstyle": "-", "color": t.muted, "lw": 0.7})
    names = {"sandia_dlc": "Sandia DLC", "sandia_dlc_substitute": "Sandia DLC, substitute",
             "call_6h": "CALL 6 h/day", "load_following": "load-following, no battery"}
    offs = {"sandia_dlc": (6, 4, "left"), "sandia_dlc_substitute": (-6, 0, "right"),
            "call_6h": (6, -2, "left"), "load_following": (6, 2, "left")}
    for k, m in d.baselines.items():
        ax.plot(m["fuel_l"], m["exposure"], "o", ms=7, mfc="none", mec=t.ink, mew=1.3,
                zorder=4)
        txt = names[k]
        if m["unserved_kwh"] > 0.5:
            txt += f"\n({m['unserved_kwh']:.0f} kWh unserved)"
        dx, dy, ha = offs[k]
        ax.annotate(txt, (m["fuel_l"], m["exposure"]), xytext=(dx, dy),
                    textcoords="offset points", fontsize=BASE_PT - 2, color=t.ink, ha=ha,
                    va="center")
    ax.text(0.99, 0.02, "open circles: rule baselines at default settings",
            transform=ax.transAxes, ha="right", va="bottom", fontsize=BASE_PT - 2.5,
            color=t.muted)
    ax.set_xlabel("Fuel over 4 days (L, published fuel curve)")
    ax.set_ylabel("Exposure index (illustrative proxy)")
    ax.set_xlim(1060, 1262)
    ax.set_ylim(135, 350)
    z = [r for r in rows if r["reserve_level"] == 0.0]
    e0, e03 = z[0]["exposure"], z[1]["exposure"]
    ax.set_title(f"A small exposure price buys most of the cut: λ 0.3 lowers the index "
                 f"{100 * (e0 - e03) / e0:.0f} % for {z[1]['fuel_l'] - z[0]['fuel_l']:.0f} L",
                 color=t.ink)
    return fig


ADV_LABELS = [
    ("1. fuel only (no windows, no reserve)", "fuel only"),
    ("2. fuel + silent windows", "fuel, silent windows"),
    ("3. fuel + windows + exposure, lambda 1", "fuel, windows, exposure λ 1"),
    ("3. fuel + windows + exposure, lambda 3", "fuel, windows, exposure λ 3"),
    ("3. fuel + windows + exposure, lambda 10", "fuel, windows, exposure λ 10"),
    ("4. fuel + windows + 4 h reserve", "fuel, windows, 4 h reserve"),
    ("5. fuel + windows + 4 h reserve + exposure, lambda 3", "all of these, λ 3"),
    ("5. fuel + windows + 4 h reserve + exposure, lambda 10", "all of these, λ 10"),
]


def fig_advantage(adv: dict, t: Theme):
    by = {r["label"]: r for r in adv["settings"]}
    mk = adv["markov"]
    fig, ax = plt.subplots(figsize=(WIDTH_IN, 4.3), layout="constrained")
    n = len(ADV_LABELS)
    ys = list(np.arange(n + 1)[::-1].astype(float))
    ys[-1] -= 0.35  # gap before the Markov row
    for (key, lab), y in zip(ADV_LABELS, ys[:n], strict=True):
        r = by[key]
        v, one = r["advantage_mpc_pct"], r["advantage_oneshot_pct"]
        ax.barh(y, v, height=0.62, color=t.accent if v >= 0 else t.neutral, zorder=2)
        ax.plot([one, one], [y - 0.36, y + 0.36], color=t.ink, lw=1.6, zorder=3)
        x_txt = max(v, one, 0) + 0.6
        ax.text(x_txt, y, f"{v:.1f} %", va="center", fontsize=BASE_PT - 1.5, color=t.ink)
    # Markov threat row: mean bar and the five seeds
    y = ys[-1]
    seeds = [o["advantage_pct"] for o in mk["per_seed"]]
    ax.barh(y, mk["mean_advantage_pct"], height=0.62, color=t.accent, alpha=0.55, zorder=2)
    ax.plot(seeds, [y] * len(seeds), "o", ms=4, mfc=t.ink, mec="none", zorder=3)
    ax.text(max(seeds) + 1.2, y, f"mean {mk['mean_advantage_pct']:.1f} %, paths "
            f"{min(seeds):.1f} to {max(seeds):.1f} %", va="center", fontsize=BASE_PT - 1.5,
            color=t.ink)
    ax.set_yticks(ys, [lab for _, lab in ADV_LABELS] + ["Markov threat, λ 3, p 0.8"])
    ax.tick_params(axis="y", length=0, colors=t.ink, labelsize=BASE_PT - 1.5)
    ax.grid(axis="y", visible=False)
    ax.axvline(0, color=t.muted, lw=0.9)
    ax.set_xlim(-3, 64)
    ax.set_xlabel("Objective cut against the best rule tuned with hindsight (%)")
    first = by[ADV_LABELS[0][0]]["advantage_mpc_pct"]
    last = by[ADV_LABELS[-1][0]]["advantage_mpc_pct"]
    fig.suptitle(f"Against hindsight-tuned rules the optimiser's gain grows from {first:.1f} % "
                 f"to {last:.1f} %", x=0.01, ha="left", fontsize=BASE_PT + 1,
                 fontweight="bold", color=t.ink)
    ax.text(0.99, 0.985, "bar: receding-horizon MILP, learns windows at notice time\n"
            "tick: one-shot MILP with perfect information\n"
            "dots: the five sampled threat paths", transform=ax.transAxes, ha="right",
            va="top", fontsize=BASE_PT - 2.5, color=t.muted, linespacing=1.4)
    return fig


def fig_sandia(sf: dict, t: Theme):
    hm, pp = sf["methods"], sf["paper"]
    b_f, b_r = pp["baseline"]["fuel_gal"], pp["baseline"]["run_h"]

    def paper_cut(k):
        return (100 * (b_f - pp[k]["fuel_gal"]) / b_f, 100 * (b_r - pp[k]["run_h"]) / b_r)

    rows = [
        ("DLC rule, literal reading", hm["dlc"], paper_cut("dlc")),
        ("DLC rule, tier re-evaluation", hm["dlc_sub"], paper_cut("dlc")),
        ("MILP, piecewise fuel (as paper)", hm["odc"], paper_cut("odc")),
    ]
    fig = plt.figure(figsize=(WIDTH_IN, 3.8), layout="constrained")
    gs = fig.add_gridspec(2, 2, height_ratios=[1, 0.07])
    axes = [fig.add_subplot(gs[0, 0])]
    axes.append(fig.add_subplot(gs[0, 1], sharey=axes[0]))
    note = fig.add_subplot(gs[1, :])
    note.axis("off")
    y = np.arange(len(rows))[::-1].astype(float)
    h = 0.36
    for j, (ax, key, xlab, xmax) in enumerate((
            (axes[0], "fuel_reduction_pct", "Fuel cut against the no-storage baseline (%)", 5.2),
            (axes[1], "run_reduction_pct", "Generator run-time cut (%)", 31.0))):
        for k, (_, m, paper) in enumerate(rows):
            ours, ref = m[key], paper[j]
            ax.barh(y[k] + h / 2, ref, height=h, color=t.neutral, alpha=0.55, zorder=2)
            ax.barh(y[k] - h / 2, ours, height=h, color=t.accent, zorder=2)
            ax.text(ref + xmax * 0.012, y[k] + h / 2, f"paper {ref:.2f} %", va="center",
                    fontsize=BASE_PT - 2.5, color=t.muted)
            ax.text(ours + xmax * 0.012, y[k] - h / 2, f"hushgrid {ours:.2f} %", va="center",
                    fontsize=BASE_PT - 2.5, color=t.ink, fontweight="bold")
        ax.set_xlim(0, xmax)
        ax.set_xlabel(xlab)
        ax.grid(axis="y", visible=False)
    axes[0].set_yticks(y, [r[0] for r in rows])
    axes[0].tick_params(axis="y", length=0, colors=t.ink, labelsize=BASE_PT - 1.5)
    odc = hm["odc"]
    axes[1].tick_params(axis="y", labelleft=False, length=0)
    fig.suptitle(f"Sandia FOB rebuilt: MILP fuel cut {odc['fuel_reduction_pct']:.2f} % (paper "
                 f"{paper_cut('odc')[0]:.2f} %), run-time cut {odc['run_reduction_pct']:.1f} % "
                 f"(paper {paper_cut('odc')[1]:.1f} %)",
                 x=0.01, ha="left", fontsize=BASE_PT + 1, fontweight="bold", color=t.ink)
    note.text(0.0, 0.5, "Calibrated baseline: the synthetic load was fitted to the paper's "
              f"no-storage totals ({b_f:,.0f} gal, {b_r:,.0f} TQG-h),\nso only the cuts test the "
              "model. Paper cuts come from its Table II. 180 days, 15 min steps, 30 kWh battery.", fontsize=BASE_PT - 2, color=t.muted, ha="left", va="center",
              transform=note.transAxes, linespacing=1.4).set_in_layout(False)
    return fig


def fig_pipeline(d: SiteRun, t: Theme):
    s = d.site
    n_modes = len(mode_universe(s))
    used = sorted(set(d.milp.modes), key=lambda x: (x.count("+"), x))
    n_windows = len(d.windows)
    silent = sum(1 for w in d.windows if w[2] == "emcon")
    fig, ax = plt.subplots(figsize=(WIDTH_IN, 3.7), layout="constrained")
    ax.set_xlim(0, 3)
    ax.set_ylim(-0.21, 2.12)
    ax.axis("off")
    g = s.generators[0]
    boxes = [
        ("1  Site YAML", (f"{len(s.generators)} x {g.rated_kw:.0f} kW sets, "
                          f"{s.pv_capacity_kw:.0f} kW PV,\n"
                          f"{s.battery.energy_kwh:.0f} kWh battery, load,\n"
                          f"{s.n} steps of {s.dt_h:g} h"), (0, 1)),
        ("2  Threat model", (f"{n_windows} windows ({silent} silent),\nnotice 2 to 6 h, or "
                             "a Markov chain;\nsilent state forbids every set"), (1, 1)),
        ("3  Exposure proxy", ("acoustic radius + heat state,\nweighted by threat and hour;"
                               "\nlinear in on/off and kW"), (2, 1)),
        ("4  Silent-period reserve", ("chance constraint: energy for\n"
                                      f"a {s.reserve.hours:g} h silent period with p = "
                                      f"{s.reserve.probability:g};\nexact p-quantile"), (2, 0)),
        ("5  MILP or MPC (HiGHS)", ("unit commitment, battery, PV;\nmin fuel + λ x exposure"
                                    "\n+ penalties; 0.5 % gap"), (1, 0)),
        ("6  Schedule + metrics", ("one mode name per interval:\n"
                                   f"{', '.join(used[:2])}, ... ({len(used)} of {n_modes} used);"
                                   "\nlitres, convoys, silent hours"), (0, 0)),
    ]
    w, h = 0.86, 0.8
    centres = {}
    for k, (head, body, (cx, cy)) in enumerate(boxes):
        x0, y0 = cx + (1 - w) / 2, cy + (1 - h) / 2
        hi = k in (2, 3)  # the parts that are new: exposure in the objective, threat reserve
        if hi:
            ax.add_patch(FancyBboxPatch((x0, y0), w, h,
                                        boxstyle="round,pad=0,rounding_size=0.05",
                                        facecolor=t.accent, alpha=0.14, edgecolor="none"))
        ax.add_patch(FancyBboxPatch((x0, y0), w, h, boxstyle="round,pad=0,rounding_size=0.05",
                                    facecolor="none", edgecolor=t.accent if hi else t.faint,
                                    lw=1.3))
        ax.text(x0 + 0.045, y0 + h - 0.09, head, fontweight="bold", color=t.ink,
                fontsize=BASE_PT - 0.5, va="top")
        ax.text(x0 + 0.045, y0 + h - 0.3, body, color=t.muted, fontsize=BASE_PT - 2,
                va="top", linespacing=1.35)
        centres[k] = (cx + 0.5, cy + 0.5, x0, y0)
    for a, b in [(0, 1), (1, 2), (2, 3), (3, 4), (4, 5)]:
        ax_, ay, ax0, ay0 = centres[a]
        bx, by, bx0, by0 = centres[b]
        if ay == by:
            p, q = ((ax0 + w, ay), (bx0, by)) if bx > ax_ else ((ax0, ay), (bx0 + w, by))
        else:
            p, q = (ax_, ay0), (bx, by0 + h)
        ax.add_patch(FancyArrowPatch(p, q, arrowstyle="-|>", mutation_scale=12, color=t.muted,
                                     lw=1.1, shrinkA=2, shrinkB=2))
    # optional input from Faultline
    y5 = centres[4][3]
    ax.text(1.5, -0.2, "optional: allowed_modes = modes Faultline has verified",
            ha="center", va="bottom", fontsize=BASE_PT - 2.5, color=t.muted, style="italic")
    ax.add_patch(FancyArrowPatch((1.5, -0.1), (1.5, y5), arrowstyle="-|>", mutation_scale=9,
                                 color=t.muted, lw=0.9, ls=(0, (2, 2)), shrinkA=0, shrinkB=1))
    ax.text(0.07, 2.11, "How hushgrid builds a schedule (counts from examples/forward_site.yaml)",
            fontweight="bold", color=t.ink, fontsize=BASE_PT + 1, va="top")
    return fig, used, n_modes


@dataclass
class ProxyData:
    lw: float
    r_day: float
    r_night: float
    bg_day: float
    bg_night: float
    tau_h: float
    heat_t: np.ndarray
    heat: np.ndarray
    run_h: float
    h_end: float
    h_1h: float


def proxy_data(site) -> ProxyData:
    lw = site.generators[0].source_lw_dba
    p = site.exposure.acoustic
    bg = np.asarray(site.background_dba)
    bg_day, bg_night = float(bg.max()), float(bg.min())
    tp = site.exposure.thermal
    dt = 0.05
    tt = np.arange(0, 6, dt)
    run_h = 3.0
    on = (tt < run_h).astype(float)
    q = heat_input(on, 0.5 * on, tp)  # half load while running
    hs = heat_states(q, dt, tp.tau_h)
    i_end = round(run_h / dt) - 1
    i_1h = round((run_h + 1.0) / dt) - 1
    return ProxyData(lw, audible_radius_m(lw, bg_day, p), audible_radius_m(lw, bg_night, p),
                     bg_day, bg_night, tp.tau_h, tt + dt, hs, run_h, float(hs[i_end]),
                     float(hs[i_1h]))


def fig_proxy(site, pd_: ProxyData, t: Theme):
    p = site.exposure.acoustic
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(WIDTH_IN, 3.5), layout="constrained",
                                 gridspec_kw={"width_ratios": [1.15, 1]})
    r = np.geomspace(5, 5000, 400)
    a1.plot(r, [level_at_db(pd_.lw, x, p) for x in r], color=t.accent, lw=2.2)
    for bg, rad, name in ((pd_.bg_day, pd_.r_day, "day"), (pd_.bg_night, pd_.r_night, "night")):
        a1.axhline(bg, color=t.muted, lw=0.9, ls=(0, (3, 2)))
        a1.plot([rad, rad], [0, bg], color=t.ink, lw=0.8)
        a1.plot([rad], [bg], "o", color=t.ink, ms=4.5)
        a1.text(rad * 1.12, bg + 1.2, f"{name} floor {bg:.0f} dBA:\nradius {rad:,.0f} m",
                fontsize=BASE_PT - 2.5, color=t.ink, va="bottom")
    a1.text(11, 69, f"one set, {pd_.lw:.0f} dBA sound power", color=t.accent,
            fontsize=BASE_PT - 2, fontweight="bold", va="bottom")
    a1.set_xscale("log")
    a1.set_xlim(5, 5000)
    a1.set_ylim(20, 80)
    a1.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _p: f"{v:,.0f}"))
    a1.set_xlabel("Distance (m, log scale)")
    a1.set_ylabel("A-weighted level (dBA)")
    a1.set_title("Acoustic term: radius where the level\nmeets the background floor",
                 fontsize=BASE_PT, color=t.ink)

    a2.axvspan(0, pd_.run_h, color=t.neutral, alpha=0.15, lw=0)
    a2.text(pd_.run_h / 2, 0.93, "set running,\nhalf load", ha="center", va="top",
            fontsize=BASE_PT - 2.5, color=t.muted)
    a2.plot(pd_.heat_t, pd_.heat, color=t.accent, lw=2.2)
    a2.annotate(f"1 h after the stop it still\ncounts {pd_.h_1h / pd_.h_end:.0%} of its "
                "running value", (pd_.run_h + 1.0, pd_.h_1h), xytext=(3.6, 0.55),
                fontsize=BASE_PT - 2.5, color=t.ink,
                arrowprops={"arrowstyle": "-", "color": t.ink, "lw": 0.7})
    a2.set_xlim(0, 6)
    a2.set_ylim(0, 1.0)
    a2.set_xlabel("Time (h)")
    a2.set_ylabel("Heat state H (fraction of full load)")
    a2.set_title(f"Thermal term: first-order heat state,\ncool-down τ = {pd_.tau_h:g} h",
                 fontsize=BASE_PT, color=t.ink)
    fig.suptitle("Exposure proxy, illustrative parameters. It is not a detection model.",
                 x=0.01, ha="left", fontsize=BASE_PT + 0.5, fontweight="bold", color=t.ink)
    return fig


# ---------------------------------------------------------------------- main


def rerun_validation() -> None:
    for script in ("advantage.py", "sandia_fob.py"):
        print(f"running validation/{script} ...", flush=True)
        subprocess.run([sys.executable, str(ROOT / "validation" / script)], check=True,
                       stdout=subprocess.DEVNULL)


def main(argv: list[str]) -> int:
    global PREVIEW_DIR
    args = list(argv)
    if "--rerun" in args:
        args.remove("--rerun")
        rerun_validation()
    if len(args) == 2 and args[0] == "--png":
        PREVIEW_DIR = Path(args[1])
    d = forward_site()
    adv = load_json("advantage.json")
    sf = load_json("sandia_fob.json")
    pd_ = proxy_data(d.site)

    written = []
    used, n_modes = [], 0
    for t in (LIGHT, DARK):
        apply_theme(t)
        written.append(save(fig_hero(d, t), "hero-dispatch-timeline", t))
        written.append(save(fig_pareto(d, t), "pareto-fuel-exposure", t))
        written.append(save(fig_advantage(adv, t), "optimiser-advantage", t))
        written.append(save(fig_sandia(sf, t), "sandia-reproduction", t))
        fig, used, n_modes = fig_pipeline(d, t)
        written.append(save(fig, "pipeline", t))
        written.append(save(fig_proxy(d.site, pd_, t), "exposure-proxy", t))

    def short(m):
        return (f"fuel {m['fuel_l']:,.0f} L, run {m['generator_run_h']:.0f} set-h, exposure "
                f"{m['exposure']:.1f}, silent {m['silent_h']:.0f} h, below reserve "
                f"{m['reserve_shortfall_h']:.0f} h, unserved {m['unserved_kwh']:.1f} kWh, "
                f"low-load {m['low_load_h']:.0f} set-h")

    print("Hero (examples/forward_site.yaml, lambda 3):")
    print(f"  MILP:       {short(d.m_milp)}; MIP gap {d.milp.mip_gap}")
    print(f"  Sandia DLC: {short(d.m_rule)}")
    print(f"  fuel cut {100 * (1 - d.m_milp['fuel_l'] / d.m_rule['fuel_l']):.1f} %, exposure cut "
          f"{100 * (1 - d.m_milp['exposure'] / d.m_rule['exposure']):.1f} %")
    print(f"  windows {d.windows}")
    print(f"  modes used by the MILP: {used} of {n_modes}")
    print("Baselines:")
    for k, m in d.baselines.items():
        print(f"  {k:22s} {short(m)}")
    print("Pareto sweep (reserve h, lambda, fuel L, exposure, shortfall h, pareto):")
    for r in d.pareto:
        print(f"  {r['reserve_level']:g} {r['lambda']:g} {r['fuel_l']:.1f} {r['exposure']:.2f} "
              f"{r['reserve_shortfall_h']:.0f} {r['pareto']}")
    print("Optimiser advantage (validation/results/advantage.json):")
    for r in adv["settings"]:
        print(f"  {r['label']}: MPC {r['advantage_mpc_pct']:.1f} %, one-shot "
              f"{r['advantage_oneshot_pct']:.1f} %, best rule {r['best_rule']['method']}")
    mk = adv["markov"]
    print(f"  markov: mean {mk['mean_advantage_pct']:.1f} %, per seed "
          + ", ".join(f"{o['advantage_pct']:.1f}" for o in mk["per_seed"]))
    print("Sandia (validation/results/sandia_fob.json):")
    for k in ("dlc", "dlc_sub", "odc", "odc_affine"):
        m = sf["methods"][k]
        print(f"  {k:10s} fuel cut {m['fuel_reduction_pct']:.2f} %, run cut "
              f"{m['run_reduction_pct']:.2f} %, cycles {m['cycles']:.0f}")
    print("Exposure proxy:")
    print(f"  L_w {pd_.lw:g} dBA: radius {pd_.r_day:.0f} m at {pd_.bg_day:g} dBA, "
          f"{pd_.r_night:.0f} m at {pd_.bg_night:g} dBA")
    print(f"  heat state: {pd_.h_end:.3f} at stop, {pd_.h_1h:.3f} 1 h later "
          f"({pd_.h_1h / pd_.h_end:.0%}), tau {pd_.tau_h:g} h")
    for p in written:
        print(f"wrote {p.relative_to(ROOT)} ({p.stat().st_size / 1024:.0f} KiB)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
