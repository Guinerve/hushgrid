"""Generator fuel curves.

A curve is a list of ``(load_fraction, fuel_rate)`` points. Two views of it are used:

* ``rate_l_per_h(p_kw)`` interpolates the published points. It is used to *report* fuel for
  every schedule, from the optimiser or from a rule. Below the first point it extends the first
  segment linearly (the idle-fuel estimate), clipped at zero.
* ``affine(lo, hi)`` fits ``fuel = a + b * p`` (a fixed term while running plus a proportional
  term) by least squares on the points inside the operating range. The MILP uses it by default.
  ``segments(lo, hi)`` gives an exact piecewise-linear form for the MILP when you ask for it.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass

import numpy as np

from .constants import L_PER_GAL

_UNIT_FACTORS = {"l_per_h": 1.0, "gal_per_h": L_PER_GAL}


@dataclass(frozen=True)
class FuelCurve:
    """Fuel rate against load for one generator.

    ``points`` are ``(load_fraction, rate)`` with rate in ``units``. A point at load fraction 0
    with rate 0 means "off" (as in the Sandia table) and is ignored.
    """

    rated_kw: float
    points: tuple[tuple[float, float], ...]
    units: str = "l_per_h"
    basis: str = ""

    def __post_init__(self) -> None:
        if self.units not in _UNIT_FACTORS:
            raise ValueError(f"fuel curve units must be one of {sorted(_UNIT_FACTORS)}")
        pts = [(float(x), float(y)) for x, y in self.points if not (x == 0 and y == 0)]
        if len(pts) < 2:
            raise ValueError("a fuel curve needs at least two points with load above zero")
        xs = [x for x, _ in pts]
        if any(b <= a for a, b in itertools.pairwise(xs)):
            raise ValueError("fuel curve load fractions must increase")
        if any(y < 0 for _, y in pts):
            raise ValueError("fuel rates must be non-negative")
        object.__setattr__(self, "points", tuple(pts))

    # -- published-curve view -------------------------------------------------------------
    @property
    def _xy_l(self) -> tuple[np.ndarray, np.ndarray]:
        f = _UNIT_FACTORS[self.units]
        xs = np.array([x for x, _ in self.points]) * self.rated_kw
        ys = np.array([y for _, y in self.points]) * f
        return xs, ys

    def rate_l_per_h(self, p_kw):
        """Fuel rate in L/h at output ``p_kw`` for a running set (vectorised)."""
        xs, ys = self._xy_l
        p = np.asarray(p_kw, dtype=float)
        out = np.interp(p, xs, ys)
        lo_slope = (ys[1] - ys[0]) / (xs[1] - xs[0])
        hi_slope = (ys[-1] - ys[-2]) / (xs[-1] - xs[-2])
        out = np.where(p < xs[0], ys[0] + lo_slope * (p - xs[0]), out)
        out = np.where(p > xs[-1], ys[-1] + hi_slope * (p - xs[-1]), out)
        return np.maximum(out, 0.0)

    # -- MILP views -----------------------------------------------------------------------
    def affine(self, lo_fraction: float, hi_fraction: float) -> tuple[float, float]:
        """Least-squares ``(a_l_per_h, b_l_per_kwh)`` for ``fuel = a + b p`` on [lo, hi].

        The fit uses the published points inside the range plus the curve values at both ends,
        so a range that falls between two points still gets a sensible fit.
        """
        lo, hi = lo_fraction * self.rated_kw, hi_fraction * self.rated_kw
        xs, _ = self._xy_l
        sample = sorted({lo, hi, *[x for x in xs if lo <= x <= hi]})
        if hi - lo < 1e-9:
            b = float((self.rate_l_per_h(hi + 1e-3) - self.rate_l_per_h(hi - 1e-3)) / 2e-3)
            return float(self.rate_l_per_h(hi)) - b * hi, b
        x = np.array(sample)
        y = self.rate_l_per_h(x)
        b, a = np.polyfit(x, y, 1)
        return float(a), float(b)

    def segments(self, lo_fraction: float, hi_fraction: float) -> list[tuple[float, float, float]]:
        """Piecewise-linear segments ``(p_lo_kw, p_hi_kw, slope_l_per_kwh)`` on [lo, hi]."""
        lo, hi = lo_fraction * self.rated_kw, hi_fraction * self.rated_kw
        xs, _ = self._xy_l
        brk = sorted({lo, hi, *[x for x in xs if lo < x < hi]})
        segs = []
        for a, b in itertools.pairwise(brk):
            fa, fb = self.rate_l_per_h(a), self.rate_l_per_h(b)
            segs.append((float(a), float(b), float((fb - fa) / (b - a))))
        if not segs:
            segs.append((lo, hi, 0.0))
        return segs

    def specific_l_per_kwh(self, p_kw):
        p = np.asarray(p_kw, dtype=float)
        return np.where(p > 0, self.rate_l_per_h(p) / np.maximum(p, 1e-12), np.inf)
