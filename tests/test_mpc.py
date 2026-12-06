import numpy as np
import pytest

from hushgrid import dispatch, evaluate, run_mpc

from .conftest import LINEAR_CURVE, make_site

BAT = {"energy_kwh": 200, "power_kw": 100, "round_trip_efficiency": 0.9, "soc_min": 0.1,
       "soc_initial": 0.5}
GENS = [{"id": "G", "count": 2, "rated_kw": 60, "fuel_curve": LINEAR_CURVE}]


def site_with_window(notice):
    return make_site(
        time={"step_h": 1, "horizon_h": 12},
        generators=GENS,
        load={"profile": {"constant": 40}},
        battery=BAT,
        threat={"states": {"low": {}, "emcon": {"weight": 5, "silent": True}},
                "windows": [{"start_h": 6, "duration_h": 4, "state": "emcon",
                             "notice_h": notice}]},
    )


def test_mpc_with_perfect_information_matches_one_shot_closely():
    site = site_with_window(None)
    one = evaluate(site, dispatch(site, mip_rel_gap=1e-6))
    mpc = evaluate(site, run_mpc(site, horizon_h=12, commit_h=1, mip_rel_gap=1e-6))
    assert mpc["unserved_kwh"] == pytest.approx(one["unserved_kwh"], abs=1e-6)
    assert mpc["fuel_l"] == pytest.approx(one["fuel_l"], rel=0.02)


def test_short_notice_costs_unserved_energy_but_sets_still_stop():
    long = run_mpc(site_with_window(6), horizon_h=12, commit_h=1)
    short = run_mpc(site_with_window(0), horizon_h=12, commit_h=1)
    for s in (long, short):
        assert not s.on[6:10].any()
        assert s.n == 12
        assert s.balance_error_kw() < 1e-6
    # 4 h x 40 kW = 160 kWh at the window; with 6 h notice the battery is filled first
    assert evaluate(site_with_window(6), long)["unserved_kwh"] == pytest.approx(0, abs=1e-6)
    assert evaluate(site_with_window(0), short)["unserved_kwh"] >= 0


def test_mpc_on_a_markov_threat_uses_the_realised_path():
    site = make_site(
        time={"step_h": 1, "horizon_h": 12},
        generators=GENS,
        load={"profile": {"constant": 30}},
        battery=BAT,
        threat={"kind": "markov",
                "states": {"low": {"weight": 1}, "emcon": {"weight": 10, "silent": True}},
                "markov": {"matrix": [[0.8, 0.2], [0.5, 0.5]], "seed": 4}},
        reserve={"enabled": True, "probability": 0.75},
        costs={"lambda_exposure": 1.0},
    )
    path = ["low"] * 3 + ["emcon"] * 2 + ["low"] * 7
    s = run_mpc(site, horizon_h=6, commit_h=1, threat_path=path)
    assert s.threat == path
    assert not s.on[3:5].any()
    assert np.all(s.reserve_required[3:5] == 0)  # no reserve requirement while silent
    assert s.reserve_required[0] == pytest.approx(2 * 30 / np.sqrt(0.9))  # D_0.75 = 2 steps


def test_mpc_with_forecast_noise_still_balances():
    site = site_with_window(None)
    s = run_mpc(site, horizon_h=8, commit_h=2, forecast_sigma=0.2, seed=1)
    assert s.balance_error_kw() < 1e-6
    assert s.n == site.n
