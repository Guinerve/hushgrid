"""A small sparse model builder on top of ``scipy.optimize.milp`` (HiGHS)."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import csr_matrix


@dataclass
class Solution:
    status: int
    message: str
    x: np.ndarray | None
    objective: float | None
    mip_gap: float | None

    @property
    def ok(self) -> bool:
        return self.x is not None


class Model:
    def __init__(self) -> None:
        self.lb: list[float] = []
        self.ub: list[float] = []
        self.integ: list[int] = []
        self.c: list[float] = []
        self.names: dict[str, np.ndarray] = {}
        self._rows: list[int] = []
        self._cols: list[int] = []
        self._vals: list[float] = []
        self._clb: list[float] = []
        self._cub: list[float] = []

    @property
    def nvars(self) -> int:
        return len(self.lb)

    def var(self, name: str, shape, lb=0.0, ub=np.inf, integer=False) -> np.ndarray:
        size = int(np.prod(shape))
        start = self.nvars
        lbs = np.broadcast_to(np.asarray(lb, float), shape).ravel()
        ubs = np.broadcast_to(np.asarray(ub, float), shape).ravel()
        self.lb.extend(float(v) for v in np.ravel(lbs))
        self.ub.extend(float(v) for v in np.ravel(ubs))
        self.integ.extend([1 if integer else 0] * size)
        self.c.extend([0.0] * size)
        idx = np.arange(start, start + size).reshape(shape)
        self.names[name] = idx
        return idx

    def cost(self, idx, coef) -> None:
        idx = np.ravel(idx)
        coef = np.broadcast_to(np.asarray(coef, float), idx.shape)
        for i, v in zip(idx, coef):
            self.c[int(i)] += float(v)

    def add(self, terms, lb=-np.inf, ub=np.inf) -> None:
        """Add one row ``lb <= sum(coef * x[idx]) <= ub``. ``terms`` is a list of (idx, coef)."""
        r = len(self._clb)
        for i, v in terms:
            if v != 0.0:
                self._rows.append(r)
                self._cols.append(int(i))
                self._vals.append(float(v))
        self._clb.append(float(lb))
        self._cub.append(float(ub))

    def eq(self, terms, rhs) -> None:
        self.add(terms, rhs, rhs)

    def le(self, terms, rhs) -> None:
        self.add(terms, -np.inf, rhs)

    def ge(self, terms, rhs) -> None:
        self.add(terms, rhs, np.inf)

    def fix(self, idx, value) -> None:
        for i in np.ravel(idx):
            self.lb[int(i)] = float(value)
            self.ub[int(i)] = float(value)

    def solve(self, time_limit: float | None = None, mip_rel_gap: float = 1e-4) -> Solution:
        n = self.nvars
        constraints = []
        if self._clb:
            a = csr_matrix((self._vals, (self._rows, self._cols)), shape=(len(self._clb), n))
            constraints.append(LinearConstraint(a, self._clb, self._cub))
        opts = {"mip_rel_gap": mip_rel_gap, "disp": False}
        if time_limit is not None:
            opts["time_limit"] = time_limit
        res = milp(
            c=np.asarray(self.c),
            constraints=constraints,
            integrality=np.asarray(self.integ),
            bounds=Bounds(np.asarray(self.lb), np.asarray(self.ub)),
            options=opts,
        )
        gap = getattr(res, "mip_gap", None)
        return Solution(res.status, res.message, res.x, res.fun if res.x is not None else None, gap)
