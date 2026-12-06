"""Site model: generators, PV, battery, load, ambient, exposure, threat, reserve, costs, modes.

``load_site(path)`` reads YAML or JSON. ``site_from_dict(d)`` builds the same from a mapping.
The format is documented in ``docs/model.md``.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np
import yaml

from . import profiles
from .exposure import AcousticParams, ExposureParams, ThermalParams
from .fuel import FuelCurve
from .threat import MarkovChain, ReserveSpec, ThreatModel, ThreatState, Window

SITE_SCHEMA_VERSION = "0.1"


@dataclass(frozen=True)
class Generator:
    id: str
    rated_kw: float
    fuel_curve: FuelCurve
    min_load_fraction: float = 0.30
    max_load_fraction: float = 1.0
    start_cost: float = 0.0
    min_up_h: float = 0.0
    min_down_h: float = 0.0
    initial_on: bool = False
    source_lw_dba: float = 98.0
    basis: str = ""

    @property
    def p_min_kw(self) -> float:
        return self.min_load_fraction * self.rated_kw

    @property
    def p_max_kw(self) -> float:
        return self.max_load_fraction * self.rated_kw


@dataclass(frozen=True)
class Battery:
    id: str
    energy_kwh: float
    power_kw: float
    round_trip_efficiency: float = 0.9
    soc_min: float = 0.1
    soc_max: float = 1.0
    soc_initial: float = 0.5
    charge_power_kw: float | None = None
    degradation_cost_per_kwh: float = 0.0
    exclusive_binary: bool = False
    terminal: str = "initial"  # "initial" (end SOC >= start SOC) or "free"
    basis: str = ""

    @property
    def eta_c(self) -> float:
        return math.sqrt(self.round_trip_efficiency)

    @property
    def eta_d(self) -> float:
        return math.sqrt(self.round_trip_efficiency)

    @property
    def p_charge_max(self) -> float:
        return self.power_kw if self.charge_power_kw is None else self.charge_power_kw


@dataclass(frozen=True)
class Costs:
    fuel_per_l: float = 1.0
    lambda_exposure: float = 0.0
    unserved_per_kwh: float = 50.0
    reserve_shortfall_per_kwh: float = 5.0
    curtailment_per_kwh: float = 0.0
    #: Penalty per kWh that a running set delivers below its minimum load. The minimum load is
    #: soft so that a model with no other way to balance stays feasible; such hours show up in
    #: the low-load metric. Set it very high to make the limit effectively hard.
    low_load_per_kwh: float = 5.0


@dataclass(frozen=True)
class ModeDef:
    """An operating mode: the set of sources in service. ``id`` should equal the Faultline
    mode id when the site is paired with a Faultline network."""

    id: str
    generators: tuple[str, ...]
    battery: bool = True
    pv: bool = True
    description: str = ""


@dataclass
class Site:
    name: str
    dt_h: float
    n: int
    start_hour: float
    generators: list[Generator]
    battery: Battery | None
    pv_capacity_kw: float
    pv_per_kw: np.ndarray
    pv_curtailable: bool
    pv_id: str
    load_kw: np.ndarray
    temperature_c: np.ndarray
    background_dba: np.ndarray
    exposure: ExposureParams
    threat: ThreatModel
    reserve: ReserveSpec
    costs: Costs
    modes: list[ModeDef] | None = None
    fuel_model: str = "affine"  # "affine" or "piecewise" (MILP only; reports use the curve)
    low_load_metric_fraction: float = 0.30
    description: str = ""
    assumptions: list[str] = field(default_factory=list)
    bases: dict[str, str] = field(default_factory=dict)
    source_path: str | None = None

    @property
    def pv_kw(self) -> np.ndarray:
        return self.pv_capacity_kw * self.pv_per_kw

    @property
    def net_load_kw(self) -> np.ndarray:
        return self.load_kw - self.pv_kw

    @property
    def hours(self) -> np.ndarray:
        return profiles.hours_of_day(self.n, self.dt_h, self.start_hour)

    @property
    def gen_ids(self) -> list[str]:
        return [g.id for g in self.generators]

    def window(self, start: int, length: int) -> Site:
        """A copy restricted to intervals ``[start, start + length)`` (clipped at the end)."""
        stop = min(self.n, start + length)
        s = replace(self)
        s.n = stop - start
        s.start_hour = (self.start_hour + start * self.dt_h) % 24.0
        s.pv_per_kw = self.pv_per_kw[start:stop]
        s.load_kw = self.load_kw[start:stop]
        s.temperature_c = self.temperature_c[start:stop]
        s.background_dba = self.background_dba[start:stop]
        return s

    def with_overrides(self, **kw) -> Site:
        s = replace(self)
        for k, v in kw.items():
            setattr(s, k, v)
        return s


# ---------------------------------------------------------------------------------------------
# Loading


def load_site(path: str | Path) -> Site:
    p = Path(path)
    text = p.read_text()
    data = json.loads(text) if p.suffix.lower() == ".json" else yaml.safe_load(text)
    site = site_from_dict(data, base_dir=p.parent)
    site.source_path = str(p)
    return site


def _gens(items) -> list[Generator]:
    out = []
    for g in items or []:
        g = dict(g)
        count = int(g.pop("count", 1))
        base_id = g.pop("id")
        fc = dict(g.pop("fuel_curve"))
        rated = float(g["rated_kw"])
        curve = FuelCurve(
            rated_kw=rated,
            points=tuple(tuple(x) for x in fc["points"]),
            units=fc.get("units", "l_per_h"),
            basis=fc.get("basis", ""),
        )
        for i in range(count):
            gid = base_id if count == 1 else f"{base_id}{i + 1}"
            out.append(
                Generator(
                    id=gid,
                    rated_kw=rated,
                    fuel_curve=curve,
                    min_load_fraction=float(g.get("min_load_fraction", 0.30)),
                    max_load_fraction=float(g.get("max_load_fraction", 1.0)),
                    start_cost=float(g.get("start_cost", 0.0)),
                    min_up_h=float(g.get("min_up_h", 0.0)),
                    min_down_h=float(g.get("min_down_h", 0.0)),
                    initial_on=bool(g.get("initial_on", False)),
                    source_lw_dba=float(g.get("source_lw_dba", 98.0)),
                    basis=g.get("basis", ""),
                )
            )
    return out


def _threat(d) -> ThreatModel:
    d = d or {}
    raw_states = d.get("states") or {"low": {"weight": 1.0}}
    states = {}
    for name, v in raw_states.items():
        v = v or {}
        states[name] = ThreatState(name, float(v.get("weight", 1.0)), bool(v.get("silent", False)))
    kind = d.get("kind", "schedule")
    default = d.get("default", next(iter(states)))
    windows = tuple(
        Window(float(w["start_h"]), float(w["duration_h"]), w.get("state", "emcon"),
               None if w.get("notice_h") is None else float(w["notice_h"]))
        for w in d.get("windows", [])
    )
    for w in windows:
        if w.state not in states:
            raise ValueError(f"window state {w.state!r} is not a declared threat state")
    markov = None
    if kind == "markov":
        m = d["markov"]
        names = tuple(m.get("states", list(states)))
        mat = tuple(tuple(float(x) for x in row) for row in m["matrix"])
        arr = np.asarray(mat)
        if arr.shape != (len(names), len(names)) or np.any(arr < 0):
            raise ValueError("markov matrix must be square, non-negative, one row per state")
        if not np.allclose(arr.sum(axis=1), 1.0, atol=1e-6):
            raise ValueError("markov matrix rows must sum to 1")
        markov = MarkovChain(names, mat, float(m.get("matrix_step_h", 1.0)),
                             m.get("initial", default), int(m.get("seed", 0)))
    elif kind != "schedule":
        raise ValueError("threat kind must be 'schedule' or 'markov'")
    return ThreatModel(states, kind, default, windows, markov)


def _exposure(d) -> ExposureParams:
    d = d or {}
    ac = AcousticParams(**(d.get("acoustic") or {}))
    th = ThermalParams(**(d.get("thermal") or {}))
    tod = d.get("time_of_day_weight")
    if tod is None:
        tod_w = tuple([1.0] * 24)
    elif isinstance(tod, dict) and "night" in tod:
        ns, ne = float(tod.get("night_start", 19)), float(tod.get("night_end", 6))
        tod_w = tuple(
            float(tod["night"]) if (h >= ns or h < ne) else float(tod.get("day", 1.0))
            for h in range(24)
        )
    else:
        vals = tod.get("daily") if isinstance(tod, dict) else tod
        if len(vals) != 24:
            raise ValueError("time_of_day_weight needs 24 values")
        tod_w = tuple(float(x) for x in vals)
    return ExposureParams(ac, th, tod_w)


def site_from_dict(d: dict, base_dir: Path | None = None) -> Site:
    sv = str(d.get("schema_version", SITE_SCHEMA_VERSION))
    if sv != SITE_SCHEMA_VERSION:
        raise ValueError(f"unsupported site schema_version {sv!r}")
    time = d.get("time") or {}
    dt_h = float(time.get("step_h", 1.0))
    horizon_h = float(time.get("horizon_h", 24.0))
    n = round(horizon_h / dt_h)
    if n <= 0 or abs(n * dt_h - horizon_h) > 1e-6:
        raise ValueError("horizon_h must be a positive multiple of step_h")
    start_hour = float(time.get("start_hour", 0.0))

    def res(spec, extra=None):
        return profiles.resolve(spec, n, dt_h, start_hour, base_dir, extra)

    bases: dict[str, str] = {}
    amb = d.get("ambient") or {}
    temperature = res(amb.get("temperature_c", 25.0))
    background = res(amb.get("background_dba", 35.0))
    bases["ambient"] = amb.get("basis", "")

    load = d.get("load") or {}
    if "profile" not in load:
        raise ValueError("site needs load.profile")
    load_kw = res(load["profile"], {"temperature_c": temperature})
    bases["load"] = load.get("basis", "")

    pv = d.get("pv") or {}
    pv_cap = float(pv.get("capacity_kw", 0.0))
    pv_per_kw = res(pv.get("profile", 0.0)) if pv_cap > 0 else np.zeros(n)
    bases["pv"] = pv.get("basis", "")

    bat = d.get("battery")
    battery = None
    if bat:
        bat = dict(bat)
        bat.setdefault("id", "BESS")
        battery = Battery(**bat)
        if not (0 <= battery.soc_min <= battery.soc_initial <= battery.soc_max <= 1):
            raise ValueError("battery needs 0 <= soc_min <= soc_initial <= soc_max <= 1")

    gens = _gens(d.get("generators"))
    ids = [g.id for g in gens] + ([battery.id] if battery else [])
    if len(set(ids)) != len(ids):
        raise ValueError("generator and battery ids must be unique")

    rs = dict(d.get("reserve") or {"enabled": False})
    if "states" in rs and rs["states"] is not None:
        rs["states"] = tuple(rs["states"])
    reserve = ReserveSpec(**rs)

    modes = None
    if d.get("modes"):
        modes = [
            ModeDef(m["id"], tuple(m.get("generators", [])), bool(m.get("battery", True)),
                    bool(m.get("pv", True)), m.get("description", ""))
            for m in d["modes"]
        ]
        for m in modes:
            for g in m.generators:
                if g not in ids:
                    raise ValueError(f"mode {m.id!r} names unknown generator {g!r}")

    site = Site(
        name=d.get("name", "site"),
        description=d.get("description", ""),
        dt_h=dt_h,
        n=n,
        start_hour=start_hour,
        generators=gens,
        battery=battery,
        pv_capacity_kw=pv_cap,
        pv_per_kw=pv_per_kw,
        pv_curtailable=bool(pv.get("curtailable", True)),
        pv_id=pv.get("id", "PV"),
        load_kw=load_kw,
        temperature_c=temperature,
        background_dba=background,
        exposure=_exposure(d.get("exposure")),
        threat=_threat(d.get("threat")),
        reserve=reserve,
        costs=Costs(**(d.get("costs") or {})),
        modes=modes,
        fuel_model=d.get("fuel_model", "affine"),
        low_load_metric_fraction=float(d.get("low_load_metric_fraction", 0.30)),
        assumptions=list(d.get("assumptions", [])),
        bases=bases,
    )
    if site.fuel_model not in ("affine", "piecewise"):
        raise ValueError("fuel_model must be 'affine' or 'piecewise'")
    return site
