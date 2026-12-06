"""Time series for load, PV, ambient temperature and background noise.

A profile spec in YAML is one of::

    {constant: 50}
    {values: [..]}                 # one value per interval (repeated if shorter)
    {daily: [24 hourly values]}    # repeated every day, linearly interpolated to the step
    {csv: path, column: name}      # one value per interval, path relative to the site file
    {synthetic: {kind: ..., ...}}  # generated, see the functions below

Every synthetic generator is labelled as synthetic in its ``basis`` and is not measured data.
"""

from __future__ import annotations

import csv
import math
from pathlib import Path

import numpy as np


def hours_of_day(n: int, dt_h: float, start_hour: float = 0.0) -> np.ndarray:
    """Local hour of day (0 to 24) at the start of each interval."""
    return (start_hour + np.arange(n) * dt_h) % 24.0


def _daily(values, n, dt_h, start_hour):
    v = np.asarray(values, dtype=float)
    if v.shape != (24,):
        raise ValueError("a 'daily' profile needs exactly 24 hourly values")
    h = hours_of_day(n, dt_h, start_hour)
    # Interpolate between hourly values, value i at hour i + 0.5 is not assumed: value i holds at
    # hour i and ramps to value i+1 at hour i+1.
    xp = np.arange(25)
    fp = np.append(v, v[0])
    return np.interp(h, xp, fp)


def synthetic_temperature(
    n: int,
    dt_h: float,
    start_hour: float = 0.0,
    start_day_of_year: int = 60,
    mean_c: float = 27.0,
    seasonal_amplitude_c: float = 8.0,
    seasonal_peak_day: int = 200,
    diurnal_amplitude_c: float = 7.0,
    peak_hour: float = 15.0,
    noise_c: float = 0.0,
    seed: int = 0,
) -> np.ndarray:
    """Seasonal cosine plus a diurnal cosine, with optional AR(1) day-to-day noise. Synthetic."""
    t_h = start_hour + np.arange(n) * dt_h
    day = start_day_of_year + t_h / 24.0
    seasonal = mean_c + seasonal_amplitude_c * np.cos(2 * math.pi * (day - seasonal_peak_day) / 365)
    hod = t_h % 24.0
    diurnal = diurnal_amplitude_c * np.cos(2 * math.pi * (hod - peak_hour) / 24)
    out = seasonal + diurnal
    if noise_c > 0:
        rng = np.random.default_rng(seed)
        days = int(np.ceil((t_h[-1] + 1) / 24)) + 1
        e = np.zeros(days)
        for i in range(1, days):
            e[i] = 0.7 * e[i - 1] + rng.normal(0, noise_c)
        out = out + np.interp(t_h / 24.0, np.arange(days), e)
    return out


def synthetic_pv(
    n: int,
    dt_h: float,
    start_hour: float = 0.0,
    start_day_of_year: int = 60,
    latitude_deg: float = -12.5,
    clearness: float = 0.75,
    cloud_variability: float = 0.0,
    derate: float = 0.85,
    seed: int = 0,
) -> np.ndarray:
    """Per-kW PV output (0 to about 0.85) from a clear-sky elevation model. Synthetic.

    Output = derate * clearness_day * max(0, sin(elevation)) ** 1.15, evaluated at the middle of
    each interval with solar time equal to local time. ``clearness_day`` is ``clearness`` times a
    daily factor drawn uniformly from ``[1 - cloud_variability, 1]``.
    """
    t_mid = start_hour + (np.arange(n) + 0.5) * dt_h
    doy = start_day_of_year + t_mid / 24.0
    decl = math.radians(23.44) * np.sin(2 * math.pi * (284 + doy) / 365)
    hour_angle = np.radians(15.0 * ((t_mid % 24.0) - 12.0))
    lat = math.radians(latitude_deg)
    sin_el = np.sin(lat) * np.sin(decl) + np.cos(lat) * np.cos(decl) * np.cos(hour_angle)
    shape = np.maximum(sin_el, 0.0) ** 1.15
    days = int(np.ceil(t_mid[-1] / 24.0)) + 2
    rng = np.random.default_rng(seed)
    daily = 1.0 - cloud_variability * rng.random(days)
    k = clearness * daily[(t_mid // 24).astype(int)]
    return derate * k * shape


def synthetic_load(
    n: int,
    dt_h: float,
    start_hour: float = 0.0,
    base_kw: float = 40.0,
    activity_kw: float = 10.0,
    hvac_kw_per_degc: float = 2.0,
    hvac_setpoint_c: float = 22.0,
    temperature_c=None,
    noise_kw: float = 0.0,
    noise_tau_h: float = 0.5,
    scale: float = 1.0,
    seed: int = 0,
) -> np.ndarray:
    """Base + daytime activity + temperature-driven cooling + AR(1) noise, in kW. Synthetic.

    The activity term is a raised cosine from 06:00 to 22:00 peaking at 14:00. The cooling term
    is ``hvac_kw_per_degc * max(0, T - setpoint)``. This is a shape for testing a dispatcher,
    not a model of any real base.
    """
    hod = hours_of_day(n, dt_h, start_hour)
    act = np.where((hod >= 6) & (hod < 22), 0.5 * (1 - np.cos(2 * math.pi * (hod - 6) / 16)), 0.0)
    out = base_kw + activity_kw * act
    if temperature_c is not None:
        out = out + hvac_kw_per_degc * np.maximum(0.0, np.asarray(temperature_c) - hvac_setpoint_c)
    if noise_kw > 0:
        rng = np.random.default_rng(seed)
        a = math.exp(-dt_h / noise_tau_h) if noise_tau_h > 0 else 0.0
        e = np.zeros(n)
        s = noise_kw * math.sqrt(1 - a * a)
        for i in range(1, n):
            e[i] = a * e[i - 1] + rng.normal(0, s)
        out = out + e
    return np.maximum(scale * out, 0.0)


def synthetic_background(
    n: int, dt_h: float, start_hour: float = 0.0, day_dba: float = 45.0, night_dba: float = 35.0,
    day_start: float = 6.0, night_start: float = 20.0,
) -> np.ndarray:
    """Two-level background noise floor in dBA with one-hour ramps. Illustrative."""
    hod = hours_of_day(n, dt_h, start_hour)
    up = np.clip(hod - day_start + 1, 0, 1)
    down = np.clip(night_start - hod, 0, 1)
    return night_dba + (day_dba - night_dba) * np.minimum(up, down)


SYNTHETIC = {
    "temperature": synthetic_temperature,
    "pv": synthetic_pv,
    "load": synthetic_load,
    "background": synthetic_background,
}


def resolve(spec, n: int, dt_h: float, start_hour: float, base_dir: Path | None = None,
            extra: dict | None = None) -> np.ndarray:
    """Turn a profile spec into an array of ``n`` values."""
    if isinstance(spec, (int, float)):
        return np.full(n, float(spec))
    if isinstance(spec, (list, tuple)):
        spec = {"values": list(spec)}
    if not isinstance(spec, dict) or len(spec) != 1:
        raise ValueError(f"bad profile spec {spec!r}")
    (kind, arg), = spec.items()
    if kind == "constant":
        return np.full(n, float(arg))
    if kind == "values":
        v = np.asarray(arg, dtype=float)
        if v.size == 0:
            raise ValueError("empty 'values' profile")
        return np.resize(v, n)
    if kind == "daily":
        return _daily(arg, n, dt_h, start_hour)
    if kind == "csv":
        path = Path(arg["path"] if isinstance(arg, dict) else arg)
        col = arg.get("column") if isinstance(arg, dict) else None
        if base_dir is not None and not path.is_absolute():
            path = base_dir / path
        with open(path, newline="") as fh:
            rows = list(csv.DictReader(fh))
        if not rows:
            raise ValueError(f"empty csv {path}")
        col = col or list(rows[0].keys())[-1]
        v = np.array([float(r[col]) for r in rows])
        return np.resize(v, n)
    if kind == "synthetic":
        params = dict(arg)
        which = params.pop("kind")
        fn = SYNTHETIC.get(which)
        if fn is None:
            raise ValueError(f"unknown synthetic profile kind {which!r}")
        params.pop("basis", None)
        if which == "load" and params.get("temperature_c") == "ambient":
            params["temperature_c"] = (extra or {}).get("temperature_c")
        return fn(n, dt_h, start_hour, **params)
    raise ValueError(f"unknown profile kind {kind!r}")
