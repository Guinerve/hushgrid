import math

import numpy as np
import pytest

from hushgrid.exposure import (
    AcousticParams,
    ThermalParams,
    audible_radius_m,
    decay_factor,
    ground_attenuation_db,
    heat_states,
    level_at_db,
    thermal_contrast,
)
from hushgrid.metrics import exposure_series

from .conftest import make_site


def test_audible_radius_free_field_closed_form():
    p = AcousticParams(absorption_db_per_km=0.0, ground_model="none")
    # L_w - 20 log10 r - 11 = L_bg  ->  r = 10 ** ((98 - 11 - 35) / 20)
    assert audible_radius_m(98, 35, p) == pytest.approx(10 ** (52 / 20), rel=1e-6)


def test_audible_radius_hits_the_floor_with_all_terms():
    p = AcousticParams(absorption_db_per_km=3.0, ground_mean_height_m=1.5, margin_db=2.0)
    r = audible_radius_m(98, 35, p)
    assert level_at_db(98, r, p) == pytest.approx(37.0, abs=1e-6)
    assert r < 10 ** (52 / 20)  # absorption and ground shorten it


def test_quieter_background_gives_larger_radius():
    p = AcousticParams()
    assert audible_radius_m(98, 30, p) > audible_radius_m(98, 45, p)


def test_iso9613_alternative_ground_term():
    assert ground_attenuation_db(100, 1.5) == pytest.approx(4.8 - 0.03 * 20)
    assert ground_attenuation_db(5, 1.5) == 0.0  # floored at zero
    assert ground_attenuation_db(100, 1.5, "none") == 0.0


def test_heat_state_rises_then_decays_with_time_constant():
    dt, tau = 0.25, 0.75
    a = decay_factor(dt, tau)
    q = np.array([1.0, 0.0, 0.0, 0.0])
    h = heat_states(q, dt, tau)
    assert h[0] == pytest.approx(1 - a)
    assert h[3] == pytest.approx((1 - a) * a**3)
    assert h[3] / h[0] == pytest.approx(math.exp(-3 * dt / tau))


def test_colder_ambient_raises_thermal_contrast():
    p = ThermalParams(reference_temp_c=25, contrast_per_degc=0.03, min_contrast=0.3)
    c = thermal_contrast([35, 25, 5], p)
    assert c[0] < c[1] < c[2]
    assert c[1] == pytest.approx(1.0)


def test_set_that_just_stopped_still_counts():
    site = make_site(time={"step_h": 1.0, "horizon_h": 3.0},
                     exposure={"thermal": {"tau_h": 1.0}})
    from hushgrid import dispatch

    sched = dispatch(site)
    sched.on[:] = False
    sched.on[0, 0] = True
    sched.p_gen[:] = 0.0
    sched.p_gen[0, 0] = 30.0
    ex = exposure_series(site, sched)
    assert ex["acoustic"][1] == 0.0
    assert ex["thermal"][1] > 0.0
    assert ex["thermal"][2] < ex["thermal"][1]


def test_exposure_scales_with_threat_and_time_of_day_weight():
    site = make_site(
        time={"step_h": 1.0, "horizon_h": 2.0, "start_hour": 22},
        threat={"states": {"low": {"weight": 1}, "high": {"weight": 4}},
                "windows": [{"start_h": 1, "duration_h": 1, "state": "high"}]},
        exposure={"thermal": {"weight": 0.0}, "time_of_day_weight": {"night": 2.0, "day": 1.0}},
        ambient={"background_dba": {"constant": 35}},
    )
    from hushgrid import dispatch

    sched = dispatch(site)
    assert sched.on.all()
    ex = exposure_series(site, sched)
    # same background, both night hours: ratio is the threat weight ratio
    assert ex["acoustic"][1] / ex["acoustic"][0] == pytest.approx(4.0)
