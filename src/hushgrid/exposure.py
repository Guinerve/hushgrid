"""The exposure index: a generic, parameterised proxy for generator signature.

This is not a detection model. It makes no claim about any real sensor, listener or observer.
It is a bookkeeping number that grows when generators run, and grows more when the site has
said that running is less welcome (threat state, time of day, cold or quiet conditions). Every
default value is illustrative and should be swept.

Per interval ``t`` and running generator ``g``::

    E[t] = W(threat[t], hour[t]) * dt_h * sum_g ( w_ac * A[g, t] * u[g, t]
                                                  + w_th * C[t] * H[g, t] )

* ``A[g, t] = r_aud[g, t] / r_ref`` is the acoustic sub-term. ``r_aud`` is the distance at
  which a simple outdoor propagation proxy brings the set's A-weighted level down to the
  background floor plus a margin (an "audible-radius-style" number). See ``audible_radius_m``.
* ``H[g, t]`` is a first-order heat state with time constant ``tau_h``. It rises towards the
  set's normalised heat output while it runs and decays after it stops, so a set that has just
  stopped still counts for a while. ``C[t]`` scales it with ambient temperature: a colder
  ambient gives a larger contrast factor. See ``heat_states``.
* ``W`` is the product of a threat-state weight and a time-of-day weight.

All terms are linear in the dispatch variables, so the MILP holds them exactly.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np


@dataclass(frozen=True)
class AcousticParams:
    """Outdoor propagation proxy. All defaults are illustrative."""

    weight: float = 1.0
    reference_radius_m: float = 200.0
    absorption_db_per_km: float = 2.0
    ground_mean_height_m: float = 1.5
    ground_model: str = "iso9613_alt"  # or "none"
    margin_db: float = 0.0
    max_radius_m: float = 20_000.0


@dataclass(frozen=True)
class ThermalParams:
    """First-order heat state. All defaults are illustrative."""

    weight: float = 1.0
    tau_h: float = 0.75
    idle_heat_fraction: float = 0.35
    reference_temp_c: float = 25.0
    contrast_per_degc: float = 0.03
    min_contrast: float = 0.3


@dataclass(frozen=True)
class ExposureParams:
    acoustic: AcousticParams = field(default_factory=AcousticParams)
    thermal: ThermalParams = field(default_factory=ThermalParams)
    #: 24 hourly weights, index = local hour of day.
    time_of_day_weight: tuple[float, ...] = tuple([1.0] * 24)


def ground_attenuation_db(r_m: float, mean_height_m: float, model: str = "iso9613_alt") -> float:
    """Ground term.

    ``iso9613_alt`` uses the form of the alternative A-weighted ground attenuation given in
    ISO 9613-2:1996, ``A_gr = 4.8 - (2 h_m / d) (17 + 300 / d)``, floored at zero. It is used here
    only as a documented shape for a proxy, not as a conformant ISO 9613-2 calculation.
    """
    if model == "none" or r_m <= 0:
        return 0.0
    if model != "iso9613_alt":
        raise ValueError(f"unknown ground model {model!r}")
    return max(0.0, 4.8 - (2.0 * mean_height_m / r_m) * (17.0 + 300.0 / r_m))


def level_at_db(lw_dba: float, r_m: float, p: AcousticParams) -> float:
    """A-weighted level at distance ``r_m`` from a point source of sound power ``lw_dba``.

    Geometric spreading uses the free-field spherical form ``L_p = L_w - 20 log10(r) - 11``
    (``11 = 10 log10(4 pi)``). Atmospheric absorption (dB/km, one broadband value) and the
    ground term are then subtracted. Refraction, barriers, spectra and directivity are ignored.
    """
    r = max(r_m, 1e-3)
    return (
        lw_dba
        - 20.0 * math.log10(r)
        - 11.0
        - p.absorption_db_per_km * r / 1000.0
        - ground_attenuation_db(r, p.ground_mean_height_m, p.ground_model)
    )


def audible_radius_m(lw_dba: float, background_dba: float, p: AcousticParams) -> float:
    """Distance at which ``level_at_db`` falls to ``background_dba + margin_db``.

    Found by bisection on a monotone bracket. Returns 0 when the level is already below the
    floor at 1 m, and ``max_radius_m`` when it never falls below it inside that radius.
    """
    target = background_dba + p.margin_db
    lo, hi = 1.0, p.max_radius_m
    if level_at_db(lw_dba, lo, p) <= target:
        return 0.0
    if level_at_db(lw_dba, hi, p) > target:
        return hi
    # The level is not strictly monotone for tiny r with the ground term, but it is monotone
    # above a few metres, which is where the bracket ends up.
    for _ in range(80):
        mid = math.sqrt(lo * hi)
        if level_at_db(lw_dba, mid, p) > target:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def thermal_contrast(temp_c, p: ThermalParams):
    """Contrast factor ``C = max(min_contrast, 1 + k (T_ref - T))`` (vectorised)."""
    t = np.asarray(temp_c, dtype=float)
    return np.maximum(p.min_contrast, 1.0 + p.contrast_per_degc * (p.reference_temp_c - t))


def heat_input(on, p_frac, p: ThermalParams):
    """Normalised heat input of a set: ``idle * u + (1 - idle) * p / P_rated``."""
    return p.idle_heat_fraction * np.asarray(on, float) + (1 - p.idle_heat_fraction) * np.asarray(
        p_frac, float
    )


def decay_factor(dt_h: float, tau_h: float) -> float:
    return math.exp(-dt_h / tau_h) if tau_h > 0 else 0.0


def heat_states(q, dt_h: float, tau_h: float, h0: float = 0.0) -> np.ndarray:
    """Exact discrete first-order response ``H[t] = a H[t-1] + (1 - a) q[t]``.

    ``q[t]`` is held over interval ``t``; ``H[t]`` is the state at the end of interval ``t``.
    """
    a = decay_factor(dt_h, tau_h)
    out = np.empty(len(q))
    h = h0
    for i, qi in enumerate(q):
        h = a * h + (1 - a) * qi
        out[i] = h
    return out


def acoustic_coefficients(lw_dba, background_dba, p: AcousticParams) -> np.ndarray:
    """``A[g, t] = r_aud / r_ref`` for every generator (rows) and interval (columns)."""
    lw = np.atleast_1d(np.asarray(lw_dba, float))
    bg = np.asarray(background_dba, float)
    cache: dict[tuple[float, float], float] = {}
    out = np.empty((len(lw), len(bg)))
    for g, lwg in enumerate(lw):
        for t, b in enumerate(bg):
            key = (round(float(lwg), 3), round(float(b), 3))
            if key not in cache:
                cache[key] = audible_radius_m(key[0], key[1], p) / p.reference_radius_m
            out[g, t] = cache[key]
    return out
