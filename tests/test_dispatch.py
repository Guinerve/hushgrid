"""MILP feasibility and optimality on tiny cases that can be checked by hand."""

import itertools

import numpy as np
import pytest

from hushgrid import dispatch, evaluate, mode_table
from hushgrid.metrics import exposure_terms, threat_weights

from .conftest import LINEAR_CURVE, make_site

BAT = {"energy_kwh": 100, "power_kw": 100, "round_trip_efficiency": 1.0, "soc_min": 0.0,
       "soc_max": 1.0, "soc_initial": 0.0, "terminal": "free"}
G2 = {"id": "G2", "rated_kw": 30, "min_load_fraction": 0.3,
      "fuel_curve": {"units": "l_per_h", "points": [[0.5, 5.0], [1.0, 7.5]]}}


def test_single_set_fuel_by_hand():
    site = make_site()
    s = dispatch(site, mip_rel_gap=1e-9)
    assert s.on[:, 0].all()
    assert s.p_gen[:, 0] == pytest.approx([30, 30])
    assert s.objective == pytest.approx(2 * (5 + 30 / 6))
    assert evaluate(site, s)["fuel_l"] == pytest.approx(20.0)
    assert s.balance_error_kw() < 1e-6
    assert s.modes == ["G1", "G1"]


def test_load_below_minimum_runs_low_and_is_counted():
    site = make_site(load={"profile": {"constant": 10}})
    s = dispatch(site, mip_rel_gap=1e-9)
    assert s.p_gen[:, 0] == pytest.approx([10, 10])
    # fuel 2 * (5 + 10/6) plus 2 h * 8 kW below the 18 kW minimum * 5 per kWh
    assert s.objective == pytest.approx(2 * (5 + 10 / 6) + 2 * 8 * 5)
    assert evaluate(site, s)["low_load_h"] == 2.0


@pytest.mark.parametrize("high_at,expect_on", [(0, [False, True]), (1, [True, False])])
def test_exposure_moves_generation_away_from_the_high_threat_interval(high_at, expect_on):
    bat = dict(BAT, soc_initial=0.2, terminal="initial")
    site = make_site(
        load={"profile": {"constant": 20}},
        battery=bat,
        threat={"states": {"low": {"weight": 1}, "high": {"weight": 50}},
                "windows": [{"start_h": high_at, "duration_h": 1, "state": "high"}]},
        costs={"fuel_per_l": 1.0, "lambda_exposure": 1.0},
    )
    s = dispatch(site, mip_rel_gap=1e-9)
    assert s.on[:, 0].tolist() == expect_on
    assert s.soc[-1] >= s.soc[0] - 1e-6
    assert s.modes[expect_on.index(False)] == "BESS"


def test_silent_window_forces_sets_off_and_battery_carries():
    site = make_site(
        time={"step_h": 1.0, "horizon_h": 3.0},
        battery=dict(BAT, soc_initial=0.5),
        threat={"states": {"low": {}, "emcon": {"weight": 5, "silent": True}},
                "windows": [{"start_h": 1, "duration_h": 1, "state": "emcon"}]},
    )
    s = dispatch(site, mip_rel_gap=1e-9)
    assert not s.on[1].any()
    assert s.discharge[1] == pytest.approx(30)
    assert s.unserved.sum() == pytest.approx(0)
    assert evaluate(site, s)["silent_violation_h"] == 0


def test_silent_window_with_too_small_battery_reports_unserved():
    site = make_site(
        time={"step_h": 1.0, "horizon_h": 3.0},
        battery=dict(BAT, energy_kwh=10, soc_initial=1.0),
        threat={"states": {"low": {}, "emcon": {"silent": True}},
                "windows": [{"start_h": 1, "duration_h": 1, "state": "emcon"}]},
    )
    s = dispatch(site, mip_rel_gap=1e-9)
    assert s.unserved[1] == pytest.approx(20)  # 30 kW load, 10 kWh available


def test_island_without_battery_keeps_one_set_running():
    site = make_site(time={"step_h": 1, "horizon_h": 3}, load={"profile": {"values": [30, 0, 30]}})
    assert dispatch(site, mip_rel_gap=1e-9).on[:, 0].tolist() == [True, True, True]


def test_minimum_down_time_keeps_the_set_on():
    # An empty battery is still a grid-forming source, so the set may stop at zero load.
    load = {"profile": {"values": [30, 0, 30]}}
    bat = dict(BAT, energy_kwh=1)
    free = make_site(time={"step_h": 1, "horizon_h": 3}, load=load, battery=bat)
    assert dispatch(free, mip_rel_gap=1e-9).on[:, 0].tolist() == [True, False, True]
    gens = [{"id": "G1", "rated_kw": 60, "fuel_curve": LINEAR_CURVE, "min_down_h": 2}]
    held = make_site(time={"step_h": 1, "horizon_h": 3}, load=load, generators=gens, battery=bat)
    assert dispatch(held, mip_rel_gap=1e-9).on[:, 0].tolist() == [True, True, True]


def test_reserve_holds_energy_against_exposure_pressure():
    site = make_site(
        time={"step_h": 1, "horizon_h": 6},
        load={"profile": {"constant": 10}},
        battery=dict(BAT, soc_initial=0.5),
        reserve={"enabled": True, "hours": 2, "probability": 1.0},
        costs={"fuel_per_l": 1.0, "lambda_exposure": 50.0, "reserve_shortfall_per_kwh": 1000},
    )
    s = dispatch(site, mip_rel_gap=1e-9)
    assert s.reserve_required == pytest.approx(np.full(6, 20.0))
    assert np.all(s.soc[:-1] >= 20.0 - 1e-6)
    off = dispatch(site.with_overrides(reserve=site.reserve.__class__(enabled=False)),
                   mip_rel_gap=1e-9)
    assert off.soc[:-1].min() < 20.0  # without the reserve it would run the battery lower


def test_reserve_shortfall_is_reported_when_infeasible():
    site = make_site(
        time={"step_h": 1, "horizon_h": 3},
        battery=dict(BAT, energy_kwh=10, soc_initial=1.0),
        reserve={"enabled": True, "hours": 4},
    )
    m = evaluate(site, dispatch(site))
    assert m["reserve_shortfall_h"] == 3.0


def test_allowed_modes_restricts_the_choice():
    site = make_site(time={"step_h": 1, "horizon_h": 2}, load={"profile": {"constant": 20}},
                     generators=[{"id": "G1", "rated_kw": 60, "fuel_curve": LINEAR_CURVE}, G2])
    assert dispatch(site, mip_rel_gap=1e-9).modes == ["G2", "G2"]  # smaller set is cheaper
    assert dispatch(site, allowed_modes=["G1"], mip_rel_gap=1e-9).modes == ["G1", "G1"]
    per = dispatch(site, allowed_modes=[["G1"], ["G1+G2", "G1"]], mip_rel_gap=1e-9)
    assert per.modes == ["G1", "G1"]
    with pytest.raises(ValueError):
        dispatch(site, allowed_modes=["G9"])


def test_mode_without_battery_blocks_battery_use():
    site = make_site(load={"profile": {"constant": 20}}, battery=dict(BAT, soc_initial=1.0))
    s = dispatch(site, allowed_modes=["G1", "BESS"], mip_rel_gap=1e-9)
    assert s.modes == ["BESS", "BESS"]  # 100 kWh covers both hours with no fuel
    s = dispatch(site, allowed_modes=["G1"], mip_rel_gap=1e-9)
    assert s.modes == ["G1", "G1"]
    assert s.discharge.sum() == 0 and s.charge.sum() == 0


def test_declared_modes_are_the_only_choices_and_names():
    modes = [{"id": "island_g1", "generators": ["G1"]},
             {"id": "silent", "generators": [], "battery": True}]
    site = make_site(load={"profile": {"constant": 20}}, battery=dict(BAT, soc_initial=0.1),
                     modes=modes, pv={"capacity_kw": 10, "profile": {"constant": 0.5}})
    s = dispatch(site, mip_rel_gap=1e-9)
    assert set(s.modes) <= {"island_g1", "silent"}
    table = mode_table(site)
    assert table == [{"id": "island_g1", "sources": ["G1", "BESS", "PV"]},
                     {"id": "silent", "sources": ["BESS", "PV"]}]


def test_aggregated_identical_sets_match_per_set_model():
    gens = [{"id": "G", "count": 3, "rated_kw": 60, "fuel_curve": LINEAR_CURVE,
             "min_up_h": 2, "start_cost": 1.0}]
    site = make_site(
        time={"step_h": 1, "horizon_h": 10},
        generators=gens,
        load={"profile": {"values": [30, 90, 140, 60, 20, 20, 100, 150, 40, 10]}},
        battery=dict(BAT, soc_initial=0.3, round_trip_efficiency=0.9),
        threat={"states": {"low": {}, "high": {"weight": 6}},
                "windows": [{"start_h": 6, "duration_h": 3, "state": "high"}]},
        costs={"fuel_per_l": 1.0, "lambda_exposure": 2.0},
    )
    agg = dispatch(site, mip_rel_gap=1e-7)
    names = [m["id"] for m in mode_table(site)]
    per = dispatch(site, allowed_modes=names, mip_rel_gap=1e-7)  # forces the per-set model
    assert agg.objective == pytest.approx(per.objective, rel=1e-5)
    # disaggregated schedule meets the minimum up time
    for g in range(3):
        runs = [len(list(r)) for k, r in itertools.groupby(agg.on[:, g]) if k]
        starts_inside = agg.on[0, g]
        checked = runs[1:] if starts_inside else runs
        assert all(r >= 2 for r in checked[:-1])


def test_optimum_matches_brute_force_enumeration():
    gens = [dict({"id": "G1", "rated_kw": 60, "fuel_curve": LINEAR_CURVE}, start_cost=3.0),
            dict(G2, start_cost=1.0)]
    loads = [20.0, 50.0, 70.0]
    site = make_site(
        time={"step_h": 1, "horizon_h": 3},
        generators=gens,
        load={"profile": {"values": loads}},
        exposure={"thermal": {"weight": 0.0}},
        ambient={"background_dba": {"values": [35, 45, 40]}},
        costs={"fuel_per_l": 1.0, "lambda_exposure": 0.7},
    )
    s = dispatch(site, mip_rel_gap=1e-9)
    ac, _ = exposure_terms(site, threat_weights(site, ["low"] * 3))
    a = [5.0, 2.5]
    pmin, pmax = [18.0, 9.0], [60.0, 30.0]
    best = np.inf
    for combo in itertools.product(range(4), repeat=3):
        on = [[bool(c & 1), bool(c & 2)] for c in combo]
        cost = 0.0
        ok = True
        prev = [False, False]
        for t, u in enumerate(on):
            lo = sum(pmin[i] for i in range(2) if u[i])
            hi = sum(pmax[i] for i in range(2) if u[i])
            if not (lo <= loads[t] <= hi):
                ok = False
                break
            cost += sum(a[i] + 0.7 * ac[i, t] for i in range(2) if u[i]) + loads[t] / 6
            cost += sum(gens[i]["start_cost"] for i in range(2) if u[i] and not prev[i])
            prev = u
        if ok:
            best = min(best, cost)
    assert s.objective == pytest.approx(best, rel=1e-6)


def test_interval_view_names_its_mode():
    site = make_site(battery=dict(BAT, soc_initial=0.5))
    s = dispatch(site, horizon=1)
    iv = s.interval(0)
    assert iv.mode == s.modes[0]
    assert iv.load_kw == 30
    assert len(s.rows()) == 1
