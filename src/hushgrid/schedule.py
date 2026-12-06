"""The dispatch result: one record per interval, each naming its operating mode."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


@dataclass(frozen=True)
class Interval:
    index: int
    time_h: float
    hour_of_day: float
    mode: str
    threat_state: str
    silent_required: bool
    gen_on: dict[str, bool]
    gen_kw: dict[str, float]
    battery_kw: float  # positive = discharge
    soc_start_kwh: float
    soc_end_kwh: float
    pv_used_kw: float
    pv_curtailed_kw: float
    load_kw: float
    unserved_kw: float
    reserve_required_kwh: float


@dataclass
class Schedule:
    site_name: str
    method: str
    dt_h: float
    start_hour: float
    gen_ids: list[str]
    on: np.ndarray  # (n, G) bool
    p_gen: np.ndarray  # (n, G) kW
    charge: np.ndarray  # (n,) kW into the battery
    discharge: np.ndarray  # (n,) kW out of the battery
    soc: np.ndarray  # (n + 1,) kWh, soc[t] is at the start of interval t
    load: np.ndarray
    pv_avail: np.ndarray
    curtailed: np.ndarray
    unserved: np.ndarray
    modes: list[str]
    threat: list[str]
    silent: np.ndarray  # (n,) bool, generators forbidden
    reserve_required: np.ndarray  # (n,) kWh above SOC_min
    objective: float | None = None
    status: str = "ok"
    solve_time_s: float = 0.0
    lambda_exposure: float = 0.0
    notes: list[str] = field(default_factory=list)
    start: int = 0  # index of the first interval in the site
    mip_gap: float | None = None  # relative MIP gap at stop (largest over MPC solves)

    @property
    def n(self) -> int:
        return len(self.load)

    @property
    def pv_used(self) -> np.ndarray:
        return self.pv_avail - self.curtailed

    def interval(self, t: int) -> Interval:
        return Interval(
            index=t,
            time_h=t * self.dt_h,
            hour_of_day=(self.start_hour + t * self.dt_h) % 24.0,
            mode=self.modes[t],
            threat_state=self.threat[t],
            silent_required=bool(self.silent[t]),
            gen_on={g: bool(self.on[t, i]) for i, g in enumerate(self.gen_ids)},
            gen_kw={g: float(self.p_gen[t, i]) for i, g in enumerate(self.gen_ids)},
            battery_kw=float(self.discharge[t] - self.charge[t]),
            soc_start_kwh=float(self.soc[t]),
            soc_end_kwh=float(self.soc[t + 1]),
            pv_used_kw=float(self.pv_used[t]),
            pv_curtailed_kw=float(self.curtailed[t]),
            load_kw=float(self.load[t]),
            unserved_kw=float(self.unserved[t]),
            reserve_required_kwh=float(self.reserve_required[t]),
        )

    def intervals(self) -> list[Interval]:
        return [self.interval(t) for t in range(self.n)]

    def balance_error_kw(self) -> float:
        lhs = self.p_gen.sum(axis=1) + self.discharge - self.charge + self.pv_used + self.unserved
        return float(np.max(np.abs(lhs - self.load))) if self.n else 0.0

    def rows(self) -> list[dict]:
        out = []
        for t in range(self.n):
            r = {
                "t": t,
                "time_h": round(t * self.dt_h, 6),
                "hour": round((self.start_hour + t * self.dt_h) % 24.0, 4),
                "mode": self.modes[t],
                "threat": self.threat[t],
                "silent_required": int(self.silent[t]),
                "load_kw": round(float(self.load[t]), 4),
                "pv_used_kw": round(float(self.pv_used[t]), 4),
                "pv_curtailed_kw": round(float(self.curtailed[t]), 4),
                "battery_kw": round(float(self.discharge[t] - self.charge[t]), 4),
                "soc_start_kwh": round(float(self.soc[t]), 4),
                "unserved_kw": round(float(self.unserved[t]), 4),
                "reserve_required_kwh": round(float(self.reserve_required[t]), 4),
            }
            for i, g in enumerate(self.gen_ids):
                r[f"{g}_kw"] = round(float(self.p_gen[t, i]), 4)
            out.append(r)
        return out

    def concat(self, other: Schedule) -> Schedule:
        """Append ``other`` (whose start SOC must equal this schedule's end SOC)."""
        return Schedule(
            site_name=self.site_name,
            method=self.method,
            dt_h=self.dt_h,
            start_hour=self.start_hour,
            gen_ids=self.gen_ids,
            on=np.vstack([self.on, other.on]),
            p_gen=np.vstack([self.p_gen, other.p_gen]),
            charge=np.concatenate([self.charge, other.charge]),
            discharge=np.concatenate([self.discharge, other.discharge]),
            soc=np.concatenate([self.soc, other.soc[1:]]),
            load=np.concatenate([self.load, other.load]),
            pv_avail=np.concatenate([self.pv_avail, other.pv_avail]),
            curtailed=np.concatenate([self.curtailed, other.curtailed]),
            unserved=np.concatenate([self.unserved, other.unserved]),
            modes=self.modes + other.modes,
            threat=self.threat + other.threat,
            silent=np.concatenate([self.silent, other.silent]),
            reserve_required=np.concatenate([self.reserve_required, other.reserve_required]),
            objective=None,
            status=self.status if other.status == "ok" else other.status,
            solve_time_s=self.solve_time_s + other.solve_time_s,
            lambda_exposure=self.lambda_exposure,
            notes=self.notes,
            start=self.start,
            mip_gap=_max_gap(self.mip_gap, other.mip_gap),
        )


def _max_gap(a, b):
    vals = [x for x in (a, b) if x is not None]
    return max(vals) if vals else None
