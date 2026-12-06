"""Receding-horizon (MPC) runner.

At each commit point the runner solves ``dispatch`` over ``horizon_h`` with what it knows, keeps
the first ``commit_h`` hours, applies them to the realised load, PV and threat state, and moves
on.

What the controller knows:

* Scheduled windows: a window with ``notice_h`` becomes known ``notice_h`` hours before it
  starts. A window without ``notice_h`` is known from the start.
* Markov threat: the controller sees the current state only. In the objective it uses the
  expected threat weight of each future interval given the current state (Chapman-Kolmogorov).
  The silent constraint applies only to intervals that are silent now. The chance-constrained
  reserve covers the risk that a silent period starts.
* Load and PV: perfect forecasts unless ``forecast_sigma`` is set, in which case the plan uses a
  noisy forecast and a simple real-time step balances the actual net load (battery first, then
  the running sets inside their limits, then curtailment or unserved load).
"""

from __future__ import annotations

import math

import numpy as np

from .dispatch import InitialState, dispatch, reserve_for, reserve_raw
from .exposure import heat_input, heat_states
from .schedule import Schedule
from .site import Site


def realised_path(site: Site, seed: int | None = None) -> list[str]:
    if site.threat.kind == "markov":
        return site.threat.sample_path(site.n, site.dt_h, seed)
    return site.threat.scheduled_path(site.n, site.dt_h)


def _slice_allowed(allowed, t, k, n):
    if allowed is None:
        return None
    allowed = list(allowed)
    if allowed and all(isinstance(a, str) for a in allowed):
        return allowed
    if len(allowed) != n:
        raise ValueError("per-interval allowed_modes must cover the whole site")
    return allowed[t:t + k]


def run_mpc(
    site: Site,
    horizon_h: float = 24.0,
    commit_h: float = 1.0,
    *,
    lam: float | None = None,
    allowed_modes=None,
    threat_path: list[str] | None = None,
    seed: int | None = None,
    forecast_sigma: float = 0.0,
    time_limit: float | None = 30.0,
    mip_rel_gap: float = 5e-3,
) -> Schedule:
    dt = site.dt_h
    n = site.n
    hz = max(1, round(horizon_h / dt))
    cm = max(1, round(commit_h / dt))
    real = list(threat_path) if threat_path is not None else realised_path(site, seed)
    raw = reserve_raw(site)
    reserve_real = reserve_for(site, real, raw)
    init = InitialState.from_site(site)
    soc_target = init.soc_kwh  # every window aims to end at the site's starting energy
    rng = np.random.default_rng(0 if seed is None else seed)
    th = site.threat
    out: Schedule | None = None
    t = 0
    while t < n:
        k = min(hz, n - t)
        # --- what the controller knows -----------------------------------------------------
        expected = None
        if th.kind == "markov":
            safe = next(s for s in th.markov.states if not th.states[s].silent)
            fpath = [real[t]] + [safe] * (k - 1)
            expected = th.expected_weights(k, dt, real[t])
        else:
            fpath = th.scheduled_path(n, dt, known_at_h=t * dt)[t:t + k]
            fpath[0] = real[t]
        # reserve on the forecast path
        full = list(real)
        full[t:t + k] = fpath
        res = reserve_for(site, full, raw)[t:t + k]
        plan_site = site
        if forecast_sigma > 0:
            plan_site = site.with_overrides(
                load_kw=site.load_kw.copy(), pv_per_kw=site.pv_per_kw.copy())
            e1 = 1 + forecast_sigma * rng.standard_normal(k)
            e2 = 1 + forecast_sigma * rng.standard_normal(k)
            e1[0] = e2[0] = 1.0  # the current interval is measured
            plan_site.load_kw[t:t + k] = np.maximum(site.load_kw[t:t + k] * e1, 0)
            plan_site.pv_per_kw[t:t + k] = np.clip(site.pv_per_kw[t:t + k] * e2, 0, 1)
        plan = dispatch(
            plan_site, k * dt, _slice_allowed(allowed_modes, t, k, n), lam=lam, start=t,
            threat_path=fpath, expected_weights=expected, reserve_kwh=res, initial=init,
            terminal_soc_kwh=soc_target, time_limit=time_limit, mip_rel_gap=mip_rel_gap, method="mpc",
        )
        c = min(cm, k)
        piece = _commit(site, plan, t, c, real, reserve_real, init)
        out = piece if out is None else out.concat(piece)
        init = _advance(site, piece, init)
        t += c
    out.method = "mpc"
    out.lambda_exposure = site.costs.lambda_exposure if lam is None else lam
    out.notes.append(f"receding horizon {horizon_h:g} h, commit {commit_h:g} h")
    return out


def _commit(site: Site, plan: Schedule, t: int, c: int, real, reserve_real, init) -> Schedule:
    """Apply the first ``c`` planned intervals to the realised data."""
    dt = site.dt_h
    bat = site.battery
    on = plan.on[:c].copy()
    p = plan.p_gen[:c].copy()
    ch = plan.charge[:c].copy()
    dis = plan.discharge[:c].copy()
    curt = np.zeros(c)
    shed = np.zeros(c)
    soc = np.zeros(c + 1)
    soc[0] = init.soc_kwh
    load = site.load_kw[t:t + c]
    pv = site.pv_kw[t:t + c]
    silent = np.array([site.threat.states[s].silent for s in real[t:t + c]])
    for i in range(c):
        if silent[i]:
            on[i] = False
            p[i] = 0.0
        net = load[i] - pv[i]
        planned = p[i].sum() + dis[i] - ch[i]
        delta = net - planned  # >0: need more supply
        smin = bat.soc_min * bat.energy_kwh if bat else 0.0
        smax = bat.soc_max * bat.energy_kwh if bat else 0.0
        if bat is not None:
            dmax = max(0.0, min(bat.power_kw, (soc[i] - smin) * bat.eta_d / dt))
            cmax = max(0.0, min(bat.p_charge_max, (smax - soc[i]) / (bat.eta_c * dt)))
            bpow = dis[i] - ch[i] + delta
            bpow = min(max(bpow, -cmax), dmax)
            delta -= bpow - (dis[i] - ch[i])
            dis[i], ch[i] = max(bpow, 0.0), max(-bpow, 0.0)
        idx = np.nonzero(on[i])[0]
        for gi in idx:
            g = site.generators[gi]
            if abs(delta) < 1e-9:
                break
            newp = min(max(p[i, gi] + delta, g.p_min_kw), g.p_max_kw)
            delta -= newp - p[i, gi]
            p[i, gi] = newp
        if delta > 1e-9:
            shed[i] = delta
        elif delta < -1e-9:
            curt[i] = min(-delta, pv[i])
            if -delta - curt[i] > 1e-6 and bat is not None:
                pass  # residual surplus would be spilled; cannot happen with exact forecasts
        if bat is not None:
            soc[i + 1] = soc[i] + (bat.eta_c * ch[i] - dis[i] / bat.eta_d) * dt
    from .modes import auto_mode_name

    modes = list(plan.modes[:c])
    for i in range(c):
        if silent[i] and not plan.silent[i]:
            modes[i] = auto_mode_name(site, [])
    return Schedule(
        site_name=site.name, method="mpc", dt_h=dt, start_hour=plan.start_hour,
        gen_ids=site.gen_ids, on=on, p_gen=np.where(on, p, 0.0), charge=ch, discharge=dis,
        soc=soc, load=load.copy(), pv_avail=pv.copy(), curtailed=curt, unserved=shed,
        modes=modes, threat=list(real[t:t + c]), silent=silent,
        reserve_required=reserve_real[t:t + c].copy(), solve_time_s=plan.solve_time_s,
        start=t,
        mip_gap=plan.mip_gap,
    )


def _advance(site: Site, piece: Schedule, init: InitialState) -> InitialState:
    dt = site.dt_h
    tp = site.exposure.thermal
    heat, hours = [], []
    for gi, g in enumerate(site.generators):
        on = piece.on[:, gi]
        q = heat_input(on, piece.p_gen[:, gi] / g.rated_kw, tp)
        heat.append(float(heat_states(q, dt, tp.tau_h, init.heat[gi])[-1]))
        last = bool(on[-1])
        run = 0
        for x in on[::-1]:
            if bool(x) == last:
                run += 1
            else:
                break
        prev_state = init.on[gi]
        h_state = run * dt + (init.hours_in_state[gi] if run == len(on) and prev_state == last
                              else 0.0)
        hours.append(h_state if math.isfinite(h_state) else 1e9)
    return InitialState(float(piece.soc[-1]), [bool(x) for x in piece.on[-1]], hours, heat)
