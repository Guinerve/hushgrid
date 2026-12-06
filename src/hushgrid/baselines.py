"""Rule-based baselines. Each returns a :class:`Schedule` evaluated with the same metrics.

* ``sandia_dlc``: the discrete-logic controller (DLC) of Headley, Schenkman and Rosewater
  (SAND2019-13719C): Force Provider tiers (add a set above 80% of the running sets' nameplate,
  drop one below 40%) with their battery logic (availability dead-band between S_L and S_P,
  battery-only "Tier 1" below 40% of one set, discharge before adding a set, charge only when
  unavailable and below 80%). With ``use_battery=False`` it is the Force Provider baseline.
* ``call_pattern``: CALL 25-1085's "generators about 6 h per day with batteries" pattern. Sets
  run in fixed daily blocks at high load and charge the battery; the battery carries the rest.
  A low-SOC start rule keeps the load served.
* ``load_following``: a well-sized load-following generator fleet without storage. Each interval
  it picks the set combination with the least fuel that can carry the net load inside its load
  limits (perfect per-interval choice).
* ``diesel_24_7``: every set on all the time, sharing the load. **Reference only.** It inflates
  savings and is not a fair comparison.

Every rule obeys silent (emission-control) intervals by switching all sets off; the battery then
carries the load and any shortfall is unserved. ``precharge_h`` (default from the site's window
notice) is a hushgrid addition: a rule-based operator who knows a silent window is coming
charges the battery before it. Rules do not use ``allowed_modes``; they report the mode they
were in.
"""

from __future__ import annotations

import math
from itertools import combinations

import numpy as np

from .modes import auto_mode_name
from .schedule import Schedule
from .site import Site


class _Battery:
    def __init__(self, site: Site, soc: float | None = None):
        b = site.battery
        self.b = b
        self.dt = site.dt_h
        if b is None:
            self.soc = 0.0
            self.smin = self.smax = 0.0
        else:
            self.smin, self.smax = b.soc_min * b.energy_kwh, b.soc_max * b.energy_kwh
            self.soc = b.soc_initial * b.energy_kwh if soc is None else soc

    @property
    def exists(self) -> bool:
        return self.b is not None

    def max_discharge(self) -> float:
        if not self.exists:
            return 0.0
        return max(0.0, min(self.b.power_kw, (self.soc - self.smin) * self.b.eta_d / self.dt))

    def max_charge(self) -> float:
        if not self.exists:
            return 0.0
        return max(0.0, min(self.b.p_charge_max, (self.smax - self.soc) / (self.b.eta_c * self.dt)))

    def apply(self, charge: float, discharge: float) -> None:
        if self.exists:
            self.soc += (self.b.eta_c * charge - discharge / self.b.eta_d) * self.dt
            self.soc = min(max(self.soc, self.smin), self.smax)

    def frac(self) -> float:
        return self.soc / self.b.energy_kwh if self.exists else 0.0


def _path(site: Site, path):
    if path is not None:
        return list(path)
    if site.threat.kind == "markov":
        return site.threat.sample_path(site.n, site.dt_h)
    return site.threat.scheduled_path(site.n, site.dt_h)


def _upcoming_silent(silent: np.ndarray, dt: float, horizon_h: float) -> np.ndarray:
    """True where a silent interval starts within ``horizon_h`` (and we are not yet silent)."""
    n = len(silent)
    k = math.ceil(horizon_h / dt)
    out = np.zeros(n, bool)
    if k <= 0:
        return out
    for t in range(n):
        if not silent[t] and silent[t + 1:t + 1 + k].any():
            out[t] = True
    return out


def _default_precharge(site: Site) -> float:
    notices = [w.notice_h for w in site.threat.windows if w.notice_h is not None]
    return min(notices) if notices else 6.0


class _Recorder:
    def __init__(self, site: Site, path, method: str, battery_in_service: bool = True):
        n, G = site.n, len(site.generators)
        self.site = site
        self.method = method
        self.path = path
        self.silent = np.array([site.threat.states[s].silent for s in path])
        self.on = np.zeros((n, G), bool)
        self.p = np.zeros((n, G))
        self.c = np.zeros(n)
        self.d = np.zeros(n)
        self.soc = np.zeros(n + 1)
        self.curt = np.zeros(n)
        self.shed = np.zeros(n)
        self.bis = battery_in_service

    def step(self, t, bat: _Battery, units: list[int], gen_total: float, charge: float,
             discharge: float, curt: float, shed: float) -> None:
        self.soc[t] = bat.soc
        if units:
            share = np.array([self.site.generators[i].rated_kw for i in units], float)
            share = gen_total * share / share.sum()
            for i, pk in zip(units, share):
                self.on[t, i] = True
                self.p[t, i] = pk
        self.c[t], self.d[t], self.curt[t], self.shed[t] = charge, discharge, curt, shed
        bat.apply(charge, discharge)
        self.soc[t + 1] = bat.soc

    def schedule(self, notes=None) -> Schedule:
        s = self.site
        bis = self.bis and s.battery is not None
        modes = []
        for t in range(s.n):
            on_ids = [g.id for i, g in enumerate(s.generators) if self.on[t, i]]
            name = auto_mode_name(s, on_ids, battery=bis)
            if s.modes:
                match = [m.id for m in s.modes
                         if set(m.generators) == set(on_ids) and m.battery == bis]
                name = match[0] if match else f"undeclared:{name}"
            modes.append(name)
        from .dispatch import reserve_for

        return Schedule(
            site_name=s.name, method=self.method, dt_h=s.dt_h, start_hour=s.start_hour,
            gen_ids=s.gen_ids, on=self.on, p_gen=self.p, charge=self.c, discharge=self.d,
            soc=self.soc, load=s.load_kw.copy(), pv_avail=s.pv_kw.copy(), curtailed=self.curt,
            unserved=self.shed, modes=modes, threat=list(self.path), silent=self.silent,
            reserve_required=reserve_for(s, self.path), notes=list(notes or []),
        )


def _silent_step(rec: _Recorder, t: int, bat: _Battery, net: float) -> None:
    """All sets off. Battery carries a deficit or absorbs a surplus."""
    if net >= 0:
        d = min(net, bat.max_discharge())
        rec.step(t, bat, [], 0.0, 0.0, d, 0.0, net - d)
    else:
        c = min(-net, bat.max_charge())
        rec.step(t, bat, [], 0.0, c, 0.0, -net - c, 0.0)


def _pick_units(current: list[int], n_on: int, run_h: np.ndarray) -> list[int]:
    """Keep the running sets; start the least-used idle sets or stop the most-used running ones.
    This balances run time across sets without swapping a running set every interval."""
    cur = list(current)
    if len(cur) > n_on:
        cur = sorted(cur, key=lambda i: run_h[i])[:n_on]
    elif len(cur) < n_on:
        idle = sorted((i for i in range(len(run_h)) if i not in cur), key=lambda i: run_h[i])
        cur = cur + idle[: n_on - len(cur)]
    return sorted(cur)


def _gen_cap(site, units):
    return sum(site.generators[i].rated_kw for i in units)


def _finish_on(rec, t, bat, units, demand, charge, discharge):
    """Units carry ``demand + charge - discharge``; spill a surplus to curtailment, shed a deficit
    above their rating."""
    site = rec.site
    gen = demand + charge - discharge
    curt = shed = 0.0
    cap = _gen_cap(site, units)
    if gen > cap:
        shed = gen - cap
        gen = cap
    if gen < 0:
        # PV surplus with sets on: absorb what the battery can, curtail the rest
        extra = min(-gen, bat.max_charge() - charge)
        charge += max(extra, 0.0)
        curt = -gen - max(extra, 0.0)
        gen = 0.0
    rec.step(t, bat, units, gen, charge, discharge, curt, shed)


# ---------------------------------------------------------------------------------------------


def sandia_dlc(
    site: Site,
    path=None,
    use_battery: bool = True,
    up: float = 0.80,
    down: float = 0.40,
    tier1: float = 0.40,
    s_low: float | None = None,
    s_prescribed: float = 0.90,
    precharge_h: float | None = None,
    variant: str = "defer",
) -> Schedule:
    """Sandia's DLC (``use_battery=True``) or the Force Provider baseline (``False``).

    ``s_low`` (S_L) defaults to the battery's ``soc_min``; ``s_prescribed`` (S_P) to 0.9. The
    paper gives neither value. Thresholds use each set's nameplate rating.

    The paper says the battery is discharged "before an additional TQG is dispatched". Two
    readings are implemented:

    * ``variant="defer"`` (literal): the battery only covers load above 80 % of the running
      sets, which defers a start. Sets stop only by the Force Provider 40 % rule.
    * ``variant="substitute"``: each interval, while the battery is available, the tier is
      re-evaluated as the fewest sets whose 80 % capacity plus the battery's available power
      covers the load, so the battery can also replace a running set.
    """
    if variant not in ("defer", "substitute"):
        raise ValueError("variant must be 'defer' or 'substitute'")
    path = _path(site, path)
    rec = _Recorder(site, path, "sandia_dlc" if use_battery else "force_provider",
                    battery_in_service=use_battery)
    bat = _Battery(site)
    if not use_battery:
        bat = _Battery(site.with_overrides(battery=None))
    s_low = (site.battery.soc_min if site.battery else 0.0) if s_low is None else s_low
    pre = _upcoming_silent(rec.silent, site.dt_h,
                           _default_precharge(site) if precharge_h is None else precharge_h)
    G = len(site.generators)
    run_h = np.zeros(G)
    current: list[int] = [i for i, g in enumerate(site.generators) if g.initial_on]
    n_on = 1 if any(g.initial_on for g in site.generators) else 0
    av = 1
    net_all = site.net_load_kw
    p_unit = site.generators[0].rated_kw if G else 0.0
    for t in range(site.n):
        prev, current = current, []
        net = float(net_all[t])
        if rec.silent[t]:
            _silent_step(rec, t, bat, net)
            n_on = 0
            continue
        if bat.exists:
            f = bat.frac()
            if f <= s_low + 1e-9:
                av = 0
            elif f >= s_prescribed - 1e-9:
                av = 1
            if pre[t] and f < (site.battery.soc_max - 0.02):
                av = 0  # known silent window ahead: hold the battery and charge it
        else:
            av = 0
        charge = discharge = 0.0
        if net <= 0 and bat.exists:
            c = min(-net, bat.max_charge())
            rec.step(t, bat, [], 0.0, c, 0.0, -net - c, 0.0)
            n_on = 0
            continue
        if bat.exists and av == 1 and net < tier1 * p_unit and net <= bat.max_discharge():
            rec.step(t, bat, [], 0.0, 0.0, net, 0.0, 0.0)  # Tier 1: battery only
            n_on = 0
            continue
        n_on = max(n_on, 1)
        while n_on > 1 and net < down * n_on * p_unit:
            n_on -= 1
        drain = 0.0
        while net > up * n_on * p_unit and n_on < G:
            excess = net - up * n_on * p_unit
            if bat.exists and av == 1:
                dmax = bat.max_discharge()
                if excess <= dmax:
                    discharge = excess
                    break
                if dmax < bat.b.power_kw - 1e-9 and excess <= bat.b.power_kw:
                    drain = dmax  # asked to defer but energy-limited: run down to S_L
            n_on += 1
        if variant == "substitute" and bat.exists and av == 1:
            dmax = bat.max_discharge()

            def fewest(cap, net=net):
                k = 1
                while k < G and net - up * k * p_unit > cap:
                    k += 1
                return k

            n_b = fewest(dmax)
            if n_b < n_on:
                n_on = n_b
                discharge = min(max(0.0, net - up * n_on * p_unit), dmax)
            elif fewest(bat.b.power_kw) < n_on and dmax < bat.b.power_kw - 1e-9:
                drain = dmax
        if discharge == 0.0 and drain > 0.0:
            # The battery was asked to cover load but is energy-limited. Discharge what is left
            # (without pushing the running sets below the 40 % rule) so SOC reaches S_L and the
            # charge phase starts; otherwise it can stall just above S_L and never recharge.
            discharge = min(drain, max(0.0, net - down * n_on * p_unit))
        if bat.exists and av == 0 and net < up * n_on * p_unit:
            want = up * n_on * p_unit - net
            if pre[t]:
                want = bat.max_charge()
                while n_on < G and net + want > up * n_on * p_unit:
                    n_on += 1
            charge = min(bat.max_charge(), max(want, 0.0))
        units = _pick_units(prev, n_on, run_h)
        current = units
        run_h[units] += site.dt_h
        _finish_on(rec, t, bat, units, net, charge, discharge)
    if use_battery:
        rec.method = f"sandia_dlc_{variant}" if variant != "defer" else "sandia_dlc"
    return rec.schedule([f"S_L = {s_low:g}, S_P = {s_prescribed:g} (assumed; not in the paper)",
                         f"variant: {variant}"])


def call_pattern(
    site: Site,
    path=None,
    blocks: list[tuple[float, float]] | None = None,
    target_load: float = 0.8,
    s_low: float | None = None,
    s_restart: float = 0.5,
    precharge_h: float | None = None,
) -> Schedule:
    """Generators in fixed daily blocks (default one 6 h block from 17:00), battery otherwise.

    During a block, enough sets run at up to ``target_load`` to carry the net load and charge the
    battery as fast as it accepts. Outside a block the battery carries the load; if its SOC falls
    to ``s_low`` (default soc_min + 0.05) the sets start and run until SOC reaches ``s_restart``.
    """
    blocks = blocks or [(17.0, 6.0)]
    path = _path(site, path)
    rec = _Recorder(site, path, "call_6h")
    bat = _Battery(site)
    if not bat.exists:
        raise ValueError("the CALL pattern needs a battery")
    s_low = site.battery.soc_min + 0.05 if s_low is None else s_low
    pre = _upcoming_silent(rec.silent, site.dt_h,
                           _default_precharge(site) if precharge_h is None else precharge_h)
    hours = site.hours
    in_block = np.zeros(site.n, bool)
    for start, dur in blocks:
        in_block |= ((hours - start) % 24.0) < dur - 1e-9
    G = len(site.generators)
    run_h = np.zeros(G)
    current: list[int] = []
    recharging = False
    for t in range(site.n):
        prev, current = current, []
        net = float(site.net_load_kw[t])
        if rec.silent[t]:
            _silent_step(rec, t, bat, net)
            continue
        f = bat.frac()
        if f <= s_low + 1e-9:
            recharging = True
        if f >= s_restart - 1e-9:
            recharging = False
        if not (in_block[t] or recharging or pre[t]):
            if net >= 0:
                d = min(net, bat.max_discharge())
                if d < net - 1e-9:
                    recharging = True  # cannot carry it: fall through to run the sets
                else:
                    rec.step(t, bat, [], 0.0, 0.0, d, 0.0, 0.0)
                    continue
            else:
                c = min(-net, bat.max_charge())
                rec.step(t, bat, [], 0.0, c, 0.0, -net - c, 0.0)
                continue
        charge_want = bat.max_charge()
        need = max(net + charge_want, 0.0)
        cap_unit = target_load * site.generators[0].rated_kw
        n_on = min(G, max(1, math.ceil(need / cap_unit - 1e-9)))
        cap = target_load * _gen_cap(site, list(range(n_on)))
        charge = max(0.0, min(charge_want, cap - net))
        units = _pick_units(prev, n_on, run_h)
        current = units
        run_h[units] += site.dt_h
        _finish_on(rec, t, bat, units, net, charge, 0.0)
    return rec.schedule([f"blocks (start h, hours): {blocks}"])


def _best_subset(site: Site, demand: float):
    """Least-fuel set combination that carries ``demand`` inside its load limits."""
    G = len(site.generators)
    best = None
    for k in range(1, G + 1):
        for combo in combinations(range(G), k):
            gens = [site.generators[i] for i in combo]
            lo = sum(g.p_min_kw for g in gens)
            hi = sum(g.p_max_kw for g in gens)
            if not (lo - 1e-9 <= demand <= hi + 1e-9):
                continue
            cap = sum(g.rated_kw for g in gens)
            fuel = sum(float(g.fuel_curve.rate_l_per_h(demand * g.rated_kw / cap)) for g in gens)
            if best is None or fuel < best[0] - 1e-12:
                best = (fuel, list(combo))
    return best[1] if best else None


def load_following(site: Site, path=None) -> Schedule:
    """No-storage, least-fuel commitment each interval. PV is curtailed to keep a set at its
    minimum load; with no PV to curtail, a set runs below minimum load (counted in metrics).
    In silent intervals the battery, if any, carries the load; afterwards the sets recharge it
    to its initial SOC. Outside that, the battery is idle."""
    path = _path(site, path)
    rec = _Recorder(site, path, "load_following")
    bat = _Battery(site)
    target = site.battery.soc_initial * site.battery.energy_kwh if bat.exists else 0.0
    G = len(site.generators)
    for t in range(site.n):
        net = float(site.net_load_kw[t])
        pv = float(site.pv_kw[t])
        if rec.silent[t]:
            _silent_step(rec, t, bat, net)
            continue
        charge = min(bat.max_charge(), max(0.0, target - bat.soc) / (bat.b.eta_c * site.dt_h)) \
            if bat.exists else 0.0
        demand = net + charge
        units = _best_subset(site, demand)
        if units is None:
            pmin = min(g.p_min_kw for g in site.generators)
            if demand < pmin:
                # curtail PV to bring one set up to its minimum load where possible
                i = int(np.argmin([g.p_min_kw for g in site.generators]))
                curt = min(pv, pmin - demand)
                gen = demand + curt
                rec.step(t, bat, [i], gen, charge, 0.0, curt, 0.0)
                continue
            units = list(range(G))
        _finish_on(rec, t, bat, units, net, charge, 0.0)
    return rec.schedule()


def diesel_24_7(site: Site, path=None) -> Schedule:
    """REFERENCE ONLY: every set on all the time (except silent intervals), sharing the load."""
    path = _path(site, path)
    rec = _Recorder(site, path, "diesel_24_7_reference")
    bat = _Battery(site)
    allu = list(range(len(site.generators)))
    for t in range(site.n):
        net = float(site.net_load_kw[t])
        if rec.silent[t]:
            _silent_step(rec, t, bat, net)
            continue
        if net < 0:
            rec.step(t, bat, allu, 0.0, 0.0, 0.0, -net, 0.0)
            continue
        _finish_on(rec, t, bat, allu, net, 0.0, 0.0)
    return rec.schedule(["reference only: inflates savings, not a fair baseline"])


BASELINES = {
    "sandia_dlc": sandia_dlc,
    "sandia_dlc_substitute": lambda site, path=None: sandia_dlc(site, path, variant="substitute"),
    "force_provider": lambda site, path=None: sandia_dlc(site, path, use_battery=False),
    "call_6h": call_pattern,
    "load_following": load_following,
    "diesel_24_7_reference": diesel_24_7,
}
