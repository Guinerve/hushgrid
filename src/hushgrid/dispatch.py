"""MILP dispatch over a horizon (scipy.optimize.milp with HiGHS).

Decision variables per interval ``t`` and generator ``g``: on/off ``u``, output ``p``, start and
stop indicators ``v`` and ``w``, heat state ``H``; battery charge ``c``, discharge ``d``, stored
energy ``S``; PV curtailment, unserved load, reserve shortfall; and, when modes are constrained,
one binary per (mode, interval). The formulation is written out in ``docs/model.md``.

Objective::

    sum_t [ fuel_cost * F[t] * dt + lambda * E[t] + start costs + battery degradation
            + penalties (unserved load, reserve shortfall, curtailment) ]
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

import numpy as np

from .exposure import decay_factor
from .lp import Model
from .metrics import exposure_terms, threat_weights
from .modes import auto_mode_name, mode_universe, resolve_allowed
from .schedule import Schedule
from .site import Site
from .threat import reserve_requirement


class DispatchError(RuntimeError):
    pass


@dataclass
class InitialState:
    """Plant state at the start of the horizon."""

    soc_kwh: float
    on: list[bool]
    hours_in_state: list[float]  # time each generator has been in its current on/off state
    heat: list[float]

    @classmethod
    def from_site(cls, site: Site) -> InitialState:
        soc = site.battery.soc_initial * site.battery.energy_kwh if site.battery else 0.0
        on = [g.initial_on for g in site.generators]
        tp = site.exposure.thermal
        heat = [
            (tp.idle_heat_fraction + (1 - tp.idle_heat_fraction) * g.min_load_fraction) if o else 0
            for g, o in zip(site.generators, on)
        ]
        return cls(soc, on, [math.inf] * len(on), heat)


def threat_path_for(site: Site, n: int, start: int = 0) -> tuple[list[str], str]:
    """Default threat path for a one-shot dispatch and a note on where it came from."""
    if site.threat.kind == "markov":
        full = site.threat.sample_path(start + n, site.dt_h)
        return full[start:], (
            "Markov threat path sampled with the chain's seed and treated as known (oracle). "
            "Use run_mpc for a controller that does not see the future path."
        )
    return site.threat.scheduled_path(start + n, site.dt_h)[start:], "scheduled threat windows"


def reserve_raw(site: Site) -> np.ndarray:
    """Reserve requirement (kWh above SOC_min) for every interval, before masking."""
    if site.battery is None or not site.reserve.enabled:
        return np.zeros(site.n)
    res = reserve_requirement(site.reserve, site.threat, site.net_load_kw, site.dt_h,
                              site.battery.eta_d)
    return res.required_kwh


def reserve_for(site: Site, path: list[str], raw: np.ndarray | None = None) -> np.ndarray:
    """Reserve requirement (kWh above SOC_min) per interval of ``site``, zero where it does not
    apply (silent intervals, or states outside ``reserve.states``)."""
    if site.battery is None or not site.reserve.enabled:
        return np.zeros(site.n)
    req = (reserve_raw(site) if raw is None else raw).copy()
    states = site.reserve.states
    for t, s in enumerate(path):
        if site.threat.states[s].silent or (states is not None and s not in states):
            req[t] = 0.0
    return req


def _identical(gens) -> bool:
    keys = {
        (g.rated_kw, g.fuel_curve, g.min_load_fraction, g.max_load_fraction, g.start_cost,
         g.source_lw_dba, g.initial_on)
        for g in gens
    }
    return len(keys) == 1


def _disaggregate(gens, init: InitialState, count: np.ndarray, total: np.ndarray, dt: float):
    """Per-set on/off and output from a block count: start the set that has been off longest,
    stop the set that has been on longest, share the output equally."""
    G = len(gens)
    n = len(count)
    on_now = list(init.on)
    age = [h if math.isfinite(h) else 1e9 for h in init.hours_in_state]
    on = np.zeros((n, G), bool)
    for t in range(n):
        k = int(count[t])
        cur = [i for i in range(G) if on_now[i]]
        if k > len(cur):
            idle = sorted((i for i in range(G) if not on_now[i]), key=lambda i: -age[i])
            for i in idle[: k - len(cur)]:
                on_now[i], age[i] = True, 0.0
        elif k < len(cur):
            for i in sorted(cur, key=lambda i: -age[i])[: len(cur) - k]:
                on_now[i], age[i] = False, 0.0
        for i in range(G):
            age[i] += dt
        on[t] = on_now
    per = np.where(count > 0, total / np.maximum(count, 1), 0.0)
    p_gen = np.where(on, per[:, None], 0.0)
    return on, p_gen


def dispatch(
    site: Site,
    horizon: float | None = None,
    allowed_modes=None,
    *,
    lam: float | None = None,
    start: int = 0,
    threat_path: list[str] | None = None,
    expected_weights: np.ndarray | None = None,
    reserve_kwh: np.ndarray | None = None,
    initial: InitialState | None = None,
    terminal_soc_kwh: float | None = None,
    time_limit: float | None = 60.0,
    mip_rel_gap: float = 5e-3,
    method: str = "milp",
) -> Schedule:
    """Optimise one horizon and return a :class:`Schedule` that names a mode per interval.

    Parameters
    ----------
    site: the site (``load_site``).
    horizon: hours to optimise from interval ``start``. ``None`` means to the end of the site.
    allowed_modes: ``None``, a list of mode names for every interval, or one list per interval.
        Names are declared mode ids, or automatic names such as ``G1+BESS`` (see ``modes``).
    lam: exposure weight lambda (cost units per exposure-index unit). Default: site costs.
    threat_path: realised threat state per interval. Default: the schedule, or a seeded Markov
        sample treated as known.
    expected_weights: optional threat weights to use in the objective instead of the path's
        weights (the receding-horizon runner passes Markov expectations here). Silent
        constraints still come from ``threat_path``.
    reserve_kwh: optional reserve requirement per interval (kWh above SOC_min).
    initial: plant state at the start. Default: from the site.
    terminal_soc_kwh: stored energy the battery should end with (soft, penalised at the
        unserved-energy price). Default: the starting energy. Applies when the battery's
        ``terminal`` is ``"initial"``.
    """
    t0 = time.perf_counter()
    dt = site.dt_h
    n_total = site.n - start
    n = n_total if horizon is None else min(n_total, round(horizon / dt))
    if n <= 0:
        raise DispatchError("empty horizon")
    sub = site.window(start, n)
    notes: list[str] = []
    if threat_path is None:
        threat_path, note = threat_path_for(site, n, start)
        notes.append(note)
    threat_path = list(threat_path)[:n]
    if len(threat_path) != n:
        raise DispatchError("threat_path is shorter than the horizon")
    silent = np.array([site.threat.states[s].silent for s in threat_path])
    if reserve_kwh is None:
        if start == 0 and n == site.n:
            full_path = threat_path
        else:
            full_path = list(threat_path_for(site, site.n)[0])
            full_path[start:start + n] = threat_path
        reserve_kwh = reserve_for(site, full_path)[start:start + n]
    reserve_kwh = np.asarray(reserve_kwh, float)[:n]
    lam = site.costs.lambda_exposure if lam is None else lam
    init = initial or InitialState.from_site(site)

    weights = threat_weights(sub, threat_path if expected_weights is None else expected_weights)
    ac, th = exposure_terms(sub, weights)

    gens = site.generators
    G = len(gens)
    bat = site.battery
    c = site.costs
    m = Model()

    # ---- generators -----------------------------------------------------------------------
    # Identical sets with no mode constraint are modelled as one block with an integer count
    # (exact for identical units with an affine fuel curve: fuel, starts and the exposure index
    # depend only on the count and the total output; the minimum up and down times become the
    # aggregated window constraints, and a first-in first-out assignment recovers a per-set
    # schedule that meets them). This removes the symmetry between identical sets.
    agg = (G > 1 and not site.modes and allowed_modes is None and _identical(gens)
           and site.fuel_model == "affine")
    tp = site.exposure.thermal
    a_decay = decay_factor(dt, tp.tau_h)
    # Thermal exposure without state variables: the heat state is linear in the inputs, so
    # sum_t th[t] H[t] = sum_tau K[tau] q[tau] + const, with K[tau] = (1-a) sum_{t>=tau} th[t]
    # a^(t-tau). The constant comes from the initial heat and does not affect the choice.
    kern = np.zeros(n)
    acc = 0.0
    for t in range(n - 1, -1, -1):
        acc = th[t] + a_decay * acc
        kern[t] = (1 - a_decay) * acc
    decay_pow = a_decay ** np.arange(1, n + 1)
    heat_const = lam * float(np.sum(th * decay_pow)) * float(sum(init.heat))

    blocks = [[gi] for gi in range(G)] if not agg else [list(range(G))]
    B = len(blocks)
    sizes = [len(b) for b in blocks]
    rep = [gens[b[0]] for b in blocks]
    u_ub = np.array([[0.0 if silent[t] else sizes[bi] for t in range(n)] for bi in range(B)])
    u = m.var("u", (B, n), 0, u_ub if B else 0, integer=True)
    p = m.var("p", (B, n), 0, np.array([[rep[bi].p_max_kw * sizes[bi]] * n for bi in range(B)])
              if B else 0)
    v = m.var("v", (B, n), 0, np.array([[sizes[bi]] * n for bi in range(B)]) if B else 0)
    w = m.var("w", (B, n), 0, np.array([[sizes[bi]] * n for bi in range(B)]) if B else 0)
    low = m.var("low", (B, n), 0, np.inf)
    m.cost(low, c.low_load_per_kwh * dt)
    for bi, blk in enumerate(blocks):
        g = rep[bi]
        n0 = sum(1 for gi in blk if init.on[gi])
        for t in range(n):
            m.ge([(p[bi, t], 1), (low[bi, t], 1), (u[bi, t], -g.p_min_kw)], 0)
            m.le([(p[bi, t], 1), (u[bi, t], -g.p_max_kw)], 0)
            terms = [(u[bi, t], 1), (v[bi, t], -1), (w[bi, t], 1)]
            if t == 0:
                m.eq(terms, float(n0))
            else:
                m.eq(terms + [(u[bi, t - 1], -1)], 0)
        ut = math.ceil(g.min_up_h / dt - 1e-9)
        dn = math.ceil(g.min_down_h / dt - 1e-9)
        for t in range(n):
            if ut > 1:
                m.le([(v[bi, k], 1) for k in range(max(0, t - ut + 1), t + 1)]
                     + [(u[bi, t], -1)], 0)
            if dn > 1:
                m.le([(w[bi, k], 1) for k in range(max(0, t - dn + 1), t + 1)]
                     + [(u[bi, t], 1)], sizes[bi])
        # units still inside their minimum up or down time at the start
        must_on = np.zeros(n)
        must_off = np.zeros(n)
        for gi in blk:
            hs = init.hours_in_state[gi]
            if init.on[gi] and ut > 1 and hs < g.min_up_h:
                keep = min(n, math.ceil((g.min_up_h - hs) / dt - 1e-9))
                for t in range(keep):
                    if silent[t]:
                        break  # a silent order overrides the minimum up time
                    must_on[t] += 1
            if (not init.on[gi]) and dn > 1 and hs < g.min_down_h:
                keep = min(n, math.ceil((g.min_down_h - hs) / dt - 1e-9))
                must_off[:keep] += 1
        for t in range(n):
            if must_on[t]:
                m.ge([(u[bi, t], 1)], must_on[t])
            if must_off[t]:
                m.le([(u[bi, t], 1)], sizes[bi] - must_off[t])

    # ---- fuel and exposure ------------------------------------------------------------------
    fuel_cost_dt = c.fuel_per_l * dt
    for bi in range(B):
        g = rep[bi]
        if site.fuel_model == "affine":
            a_f, b_f = g.fuel_curve.affine(g.min_load_fraction, g.max_load_fraction)
            m.cost(u[bi], fuel_cost_dt * a_f)
            m.cost(p[bi], fuel_cost_dt * b_f)
        else:
            segs = g.fuel_curve.segments(g.min_load_fraction, g.max_load_fraction)
            k_n = len(segs)
            z = m.var(f"z{bi}", (k_n, n), 0, 1, integer=True)
            x = m.var(f"x{bi}", (k_n, n), 0, np.inf)
            for t in range(n):
                m.eq([(z[k, t], 1) for k in range(k_n)] + [(u[bi, t], -1)], 0)
                m.eq([(x[k, t], 1) for k in range(k_n)] + [(p[bi, t], -1)], 0)
                for k, (lo, hi, _s) in enumerate(segs):
                    m.ge([(x[k, t], 1), (z[k, t], -lo)], 0)
                    m.le([(x[k, t], 1), (z[k, t], -hi)], 0)
            for k, (lo, _hi, sl) in enumerate(segs):
                f_lo = float(g.fuel_curve.rate_l_per_h(lo))
                m.cost(z[k], fuel_cost_dt * (f_lo - sl * lo))
                m.cost(x[k], fuel_cost_dt * sl)
        m.cost(v[bi], g.start_cost)
        m.cost(u[bi], lam * (ac[blocks[bi][0]] + kern * tp.idle_heat_fraction))
        m.cost(p[bi], lam * kern * (1 - tp.idle_heat_fraction) / g.rated_kw)

    # Symmetry breaking for identical single units that are not aggregated (piecewise fuel)
    # and have no minimum up or down time beyond one step.
    if (not agg and G > 1 and not site.modes and allowed_modes is None and _identical(gens)
            and all(g.min_up_h <= dt and g.min_down_h <= dt for g in gens)
            and len(set(init.on)) == 1):
        for gi in range(G - 1):
            for t in range(n):
                m.ge([(u[gi, t], 1), (u[gi + 1, t], -1)], 0)

    # ---- battery ----------------------------------------------------------------------------
    if bat is not None:
        smin, smax = bat.soc_min * bat.energy_kwh, bat.soc_max * bat.energy_kwh
        ch = m.var("c", (n,), 0, bat.p_charge_max)
        dis = m.var("d", (n,), 0, bat.power_kw)
        s = m.var("s", (n + 1,), smin, smax)
        s0 = min(max(init.soc_kwh, smin), smax)
        m.fix(s[0], s0)
        for t in range(n):
            m.eq([(s[t + 1], 1), (s[t], -1), (ch[t], -bat.eta_c * dt), (dis[t], dt / bat.eta_d)], 0)
        if bat.exclusive_binary:
            y = m.var("y", (n,), 0, 1, integer=True)
            for t in range(n):
                m.le([(ch[t], 1), (y[t], -bat.p_charge_max)], 0)
                m.le([(dis[t], 1), (y[t], bat.power_kw)], bat.power_kw)
        m.cost(dis, bat.degradation_cost_per_kwh * dt + 1e-6)
        m.cost(ch, 1e-6)
        if bat.terminal == "initial":
            term = m.var("term_short", (1,), 0, np.inf)
            target = s0 if terminal_soc_kwh is None else min(terminal_soc_kwh, smax)
            m.ge([(s[n], 1), (term[0], 1)], target)
            m.cost(term, c.unserved_per_kwh)
        applies = reserve_kwh > 1e-9
        if applies.any():
            rs = m.var("rshort", (n,), 0, np.where(applies, np.inf, 0.0))
            for t in np.nonzero(applies)[0]:
                m.ge([(s[t], 1), (rs[t], 1)], smin + reserve_kwh[t])
            m.cost(rs, c.reserve_shortfall_per_kwh)
    else:
        ch = dis = s = None

    # ---- PV, unserved load, balance ---------------------------------------------------------
    pv = sub.pv_kw
    curt_ub = pv if (site.pv_curtailable or site.modes or allowed_modes is not None) else 0 * pv
    curt = m.var("curt", (n,), 0, curt_ub)
    shed = m.var("shed", (n,), 0, sub.load_kw)
    m.cost(curt, c.curtailment_per_kwh * dt + 1e-7)
    m.cost(shed, c.unserved_per_kwh * dt)
    for t in range(n):
        terms = [(p[bi, t], 1) for bi in range(B)] + [(curt[t], -1), (shed[t], 1)]
        if bat is not None:
            terms += [(dis[t], 1), (ch[t], -1)]
        m.eq(terms, sub.load_kw[t] - pv[t])

    # ---- operating modes --------------------------------------------------------------------
    allowed = resolve_allowed(site, allowed_modes, n)
    mvars = None
    universe = None
    if allowed is not None:
        universe = mode_universe(site)
        names = [md.id for md in universe]
        extra = [md for per in allowed for md in per if md.id not in names]
        for md in extra:
            if md.id not in names:
                universe.append(md)
                names.append(md.id)
        K = len(universe)
        ok = np.zeros((K, n))
        for t, per in enumerate(allowed):
            for md in per:
                ok[names.index(md.id), t] = 1.0
        mvars = m.var("mode", (K, n), 0, ok, integer=True)
        gid = site.gen_ids
        for t in range(n):
            m.eq([(mvars[k, t], 1) for k in range(K)], 1)
            for gi in range(G):
                m.eq([(u[gi, t], 1)] + [(mvars[k, t], -1) for k in range(K)
                                        if gid[gi] in universe[k].generators], 0)
            if bat is not None:
                off = [k for k in range(K) if not universe[k].battery]
                if off:
                    m.le([(ch[t], 1)] + [(mvars[k, t], bat.p_charge_max) for k in off],
                         bat.p_charge_max)
                    m.le([(dis[t], 1)] + [(mvars[k, t], bat.power_kw) for k in off], bat.power_kw)
            nopv = [k for k in range(K) if not universe[k].pv]
            if nopv and pv[t] > 0:
                m.ge([(curt[t], 1)] + [(mvars[k, t], -pv[t]) for k in nopv], 0)
    elif bat is None and G:
        for t in range(n):
            if not silent[t]:
                m.ge([(u[bi, t], 1) for bi in range(B)], 1)

    sol = m.solve(time_limit=time_limit, mip_rel_gap=mip_rel_gap)
    if not sol.ok:
        raise DispatchError(f"MILP failed: status {sol.status}: {sol.message}")
    x = sol.x

    if agg:
        on, p_gen = _disaggregate(gens, init, np.rint(x[u][0]).astype(int), x[p][0], dt)
    elif G:
        on = x[u].T > 0.5
        p_gen = np.where(on, x[p].T, 0.0)
    else:
        on, p_gen = np.zeros((n, 0), bool), np.zeros((n, 0))
    if bat is not None:
        chv, disv, socv = x[ch], x[dis], x[s]
        chv = np.where(chv < 1e-7, 0.0, chv)
        disv = np.where(disv < 1e-7, 0.0, disv)
    else:
        chv = disv = np.zeros(n)
        socv = np.zeros(n + 1)
    curtv = np.clip(x[curt], 0, None)
    shedv = np.clip(x[shed], 0, None)
    if mvars is not None:
        idx = np.argmax(x[mvars], axis=0)
        modes = [universe[k].id for k in idx]
    else:
        modes = [auto_mode_name(site, [gg.id for gi, gg in enumerate(gens) if on[t, gi]])
                 for t in range(n)]
    status = "ok" if sol.status == 0 else "time limit"
    gap = float(sol.mip_gap) if sol.mip_gap is not None else None
    if gap is not None and gap > mip_rel_gap * 1.01:
        notes.append(f"time limit reached; relative MIP gap {gap:.3g}")
    return Schedule(
        site_name=site.name,
        method=method,
        dt_h=dt,
        start_hour=sub.start_hour,
        gen_ids=site.gen_ids,
        on=on,
        p_gen=p_gen,
        charge=chv,
        discharge=disv,
        soc=socv,
        load=sub.load_kw.copy(),
        pv_avail=pv.copy(),
        curtailed=curtv,
        unserved=shedv,
        modes=modes,
        threat=threat_path,
        silent=silent,
        reserve_required=reserve_kwh.copy(),
        objective=None if sol.objective is None else sol.objective + heat_const,
        status=status,
        solve_time_s=time.perf_counter() - t0,
        lambda_exposure=lam,
        notes=notes,
        start=start,
        mip_gap=gap,
    )
