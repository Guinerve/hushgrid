"""Threat states, emission-control (silent) windows and the chance-constrained battery reserve.

The threat state is exogenous: dispatch does not change it. Two forms are supported.

* ``schedule``: a default state plus windows ``{start_h, duration_h, state}``. Windows may carry
  ``notice_h``: the receding-horizon runner learns of a window only that many hours before it
  starts. The one-shot dispatcher knows every window.
* ``markov``: a discrete-time Markov chain with a transition matrix per ``matrix_step_h``.

A state with ``silent: true`` forbids every generator from running.

Reserve
-------
The rule: while the site is not silent, the battery's stored energy at the start of each
interval must cover the net load of a silent period that starts then, with probability ``p``::

    P( SOC[t] - SOC_min >= X[t] ) >= p,     X[t] = sum_{k=t}^{t+D-1} max(0, L[k] - PV[k]) dt / eta_d

The uncertainty is in ``D`` (the silent-period length) and, optionally, in the net load
(independent multiplicative normal errors with standard deviation ``load_sigma``). Because the
uncertainty appears only on the right-hand side, the chance constraint is equivalent to
``SOC[t] - SOC_min >= q_p(X[t])`` where ``q_p`` is the p-quantile. Two ways to get it:

* ``quantile`` (deterministic equivalent). ``X[t]`` is non-decreasing in ``D``, so with no load
  error ``q_p(X[t]) = X[t](D_p)`` with ``D_p`` the p-quantile of ``D``. This is exact. With load
  error it uses ``D`` at quantile ``sqrt(p)`` and a normal bound at quantile ``sqrt(p)``; the
  two events are independent, so the result is a conservative (valid) bound, not the exact one.
* ``scenario``: draw ``n_scenarios`` samples of ``D`` and the load errors, compute ``X[t]`` for
  each, and take the empirical p-quantile per interval. This estimates the exact quantile; its
  sampling error shrinks as ``n_scenarios`` grows.

``D`` comes from ``hours`` (fixed), from a geometric distribution with ``mean_h``, or, with a
Markov chain, from the sojourn time in the silent state (geometric with parameter
``1 - P[silent, silent]``).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from scipy.linalg import expm, logm
from scipy.stats import norm


@dataclass(frozen=True)
class ThreatState:
    name: str
    weight: float = 1.0
    silent: bool = False


@dataclass(frozen=True)
class Window:
    start_h: float
    duration_h: float
    state: str
    notice_h: float | None = None  # None: known from the start


@dataclass(frozen=True)
class MarkovChain:
    states: tuple[str, ...]
    matrix: tuple[tuple[float, ...], ...]
    matrix_step_h: float = 1.0
    initial: str | None = None
    seed: int = 0

    def matrix_for(self, dt_h: float) -> np.ndarray:
        p = np.asarray(self.matrix, dtype=float)
        if abs(dt_h - self.matrix_step_h) < 1e-12:
            return p
        ratio = dt_h / self.matrix_step_h
        if abs(ratio - round(ratio)) < 1e-9:
            return np.linalg.matrix_power(p, round(ratio))
        # Sub-step (or non-integer) ratio: use the matrix logarithm. Not every Markov matrix has
        # a valid root (the "embedding problem"); refuse rather than silently distort it.
        q = np.real(logm(p)) / self.matrix_step_h
        pd = np.real(expm(q * dt_h))
        if pd.min() < -1e-6:
            raise ValueError(
                f"the threat transition matrix has no valid Markov root for a {dt_h:g} h step; "
                "give the matrix at the site step (markov.matrix_step_h)"
            )
        pd = np.clip(pd, 0.0, None)
        return pd / pd.sum(axis=1, keepdims=True)


@dataclass(frozen=True)
class ThreatModel:
    states: dict[str, ThreatState]
    kind: str = "schedule"  # "schedule" or "markov"
    default: str = "low"
    windows: tuple[Window, ...] = ()
    markov: MarkovChain | None = None

    def state_index(self) -> dict[str, int]:
        return {s: i for i, s in enumerate(self.states)}

    def scheduled_path(self, n: int, dt_h: float, known_at_h: float | None = None) -> list[str]:
        """State per interval from the schedule. With ``known_at_h`` set, windows whose notice
        has not yet arrived at that time are left out (they are not yet known)."""
        path = [self.default] * n
        for w in self.windows:
            if (known_at_h is not None and w.notice_h is not None
                    and known_at_h < w.start_h - w.notice_h):
                continue
            i0 = math.floor(w.start_h / dt_h + 1e-9)
            i1 = math.ceil((w.start_h + w.duration_h) / dt_h - 1e-9)
            for i in range(max(i0, 0), min(i1, n)):
                path[i] = w.state
        return path

    def sample_path(self, n: int, dt_h: float, seed: int | None = None) -> list[str]:
        """One realisation of the Markov chain (or the schedule, for ``kind: schedule``)."""
        if self.kind != "markov":
            return self.scheduled_path(n, dt_h)
        mc = self.markov
        p = mc.matrix_for(dt_h)
        rng = np.random.default_rng(mc.seed if seed is None else seed)
        idx = list(mc.states).index(mc.initial or self.default)
        out = []
        for _ in range(n):
            out.append(mc.states[idx])
            idx = int(rng.choice(len(mc.states), p=p[idx]))
        return out

    def expected_weights(self, n: int, dt_h: float, current: str) -> np.ndarray:
        """Expected threat weight per interval given the current state (Markov only)."""
        mc = self.markov
        p = mc.matrix_for(dt_h)
        w = np.array([self.states[s].weight for s in mc.states])
        dist = np.zeros(len(mc.states))
        dist[list(mc.states).index(current)] = 1.0
        out = np.empty(n)
        for i in range(n):
            out[i] = dist @ w
            dist = dist @ p
        return out

    def silent_states(self) -> list[str]:
        return [s for s, st in self.states.items() if st.silent]

    def silent_self_transition(self, dt_h: float) -> float | None:
        """Probability of staying silent for one more step (largest over silent states)."""
        if self.kind != "markov":
            return None
        mc = self.markov
        p = mc.matrix_for(dt_h)
        vals = [p[mc.states.index(s), mc.states.index(s)] for s in self.silent_states()
                if s in mc.states]
        return max(vals) if vals else None


@dataclass(frozen=True)
class ReserveSpec:
    """Chance-constrained silent-period reserve. ``probability`` is ``p``."""

    hours: float | None = None
    probability: float = 1.0
    method: str = "quantile"  # "quantile" or "scenario"
    mean_h: float | None = None  # geometric duration with this mean, if no hours or chain
    load_sigma: float = 0.0
    n_scenarios: int = 2000
    seed: int = 0
    states: tuple[str, ...] | None = None  # states in which the reserve applies (None: non-silent)
    enabled: bool = True
    extra_kwh: float = 0.0


@dataclass
class ReserveResult:
    required_kwh: np.ndarray  # per interval, energy above SOC_min needed at the start of t
    duration_steps: int | None  # D_p for the quantile method, None for scenario
    method: str
    note: str = ""
    samples: dict = field(default_factory=dict)


def geometric_quantile_steps(stay_prob: float, p: float) -> int:
    """Smallest k >= 1 with ``P(D <= k) = 1 - stay_prob**k >= p`` for geometric D on {1, 2, ...}."""
    if p >= 1.0:
        raise ValueError("p = 1 needs a fixed 'hours'; the geometric tail is unbounded")
    if stay_prob <= 0:
        return 1
    return max(1, math.ceil(math.log(1 - p) / math.log(stay_prob) - 1e-12))


def _energy_windows(net_kw: np.ndarray, dt_h: float, d_steps: int, n: int) -> np.ndarray:
    """``sum_{k=t}^{t+d-1} net[k] * dt`` for t < n; ``net_kw`` must have length >= n + d - 1."""
    c = np.concatenate([[0.0], np.cumsum(net_kw * dt_h)])
    t = np.arange(n)
    return c[t + d_steps] - c[t]


def _extend(x: np.ndarray, extra: int, dt_h: float) -> np.ndarray:
    """Pad a series by repeating its last 24 h (or all of it if shorter)."""
    if extra <= 0:
        return x
    day = max(1, round(24.0 / dt_h))
    tail = x[-day:] if len(x) >= day else x
    reps = int(np.ceil(extra / len(tail)))
    return np.concatenate([x, np.tile(tail, reps)[:extra]])


def reserve_requirement(
    spec: ReserveSpec,
    threat: ThreatModel | None,
    net_kw: np.ndarray,
    dt_h: float,
    eta_discharge: float,
) -> ReserveResult:
    """Energy (kWh above SOC_min) the battery must hold at the start of each interval."""
    n = len(net_kw)
    net = np.maximum(np.asarray(net_kw, float), 0.0)
    if not spec.enabled:
        return ReserveResult(np.zeros(n), 0, "off")

    stay = threat.silent_self_transition(dt_h) if threat is not None else None

    def duration_sampler(rng, size):
        if spec.hours is not None:
            return np.full(size, max(1, round(spec.hours / dt_h)))
        if stay is not None:
            return rng.geometric(1 - stay, size)
        if spec.mean_h is not None:
            return rng.geometric(min(1.0, dt_h / spec.mean_h), size)
        raise ValueError("reserve needs 'hours', 'mean_h' or a Markov chain with a silent state")

    p = spec.probability
    if spec.method == "quantile":
        p_d = p if spec.load_sigma == 0 else math.sqrt(p)
        if spec.hours is not None:
            d = max(1, round(spec.hours / dt_h))
        elif stay is not None:
            d = geometric_quantile_steps(stay, p_d)
        elif spec.mean_h is not None:
            d = geometric_quantile_steps(1 - min(1.0, dt_h / spec.mean_h), p_d)
        else:
            raise ValueError("reserve needs 'hours', 'mean_h' or a Markov chain with a silent state")
        ext = _extend(net, d, dt_h)
        req = _energy_windows(ext, dt_h, d, n)
        note = f"deterministic equivalent: D_p = {d} steps ({d * dt_h:g} h)"
        if spec.load_sigma > 0:
            c = np.concatenate([[0.0], np.cumsum((ext * dt_h) ** 2)])
            sd = spec.load_sigma * np.sqrt(c[np.arange(n) + d] - c[np.arange(n)])
            req = req + norm.ppf(math.sqrt(p)) * sd
            note += f"; load error bound at quantile sqrt(p) = {math.sqrt(p):.4f} (conservative)"
        return ReserveResult(req / eta_discharge + spec.extra_kwh, d, "quantile", note)

    if spec.method == "scenario":
        rng = np.random.default_rng(spec.seed)
        ds = duration_sampler(rng, spec.n_scenarios)
        dmax = int(ds.max())
        ext = _extend(net, dmax, dt_h)
        samples = np.empty((spec.n_scenarios, n))
        for j, d in enumerate(ds):
            if spec.load_sigma > 0:
                e = ext * (1 + spec.load_sigma * rng.standard_normal(len(ext)))
                samples[j] = _energy_windows(np.maximum(e, 0), dt_h, int(d), n)
            else:
                samples[j] = _energy_windows(ext, dt_h, int(d), n)
        req = np.quantile(samples, p, axis=0, method="higher")
        note = f"scenario quantile, {spec.n_scenarios} samples, seed {spec.seed}"
        return ReserveResult(req / eta_discharge + spec.extra_kwh, None, "scenario", note,
                             {"durations_steps": ds})
    raise ValueError(f"unknown reserve method {spec.method!r}")
