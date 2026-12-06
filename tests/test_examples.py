import dataclasses

import pytest

from hushgrid import dispatch, evaluate, load_site, sandia_dlc

from .conftest import EXAMPLES


def test_forward_site_dispatch_is_feasible_and_silent_where_ordered():
    site = load_site(EXAMPLES / "forward_site.yaml")
    s = dispatch(site, horizon=48)
    m = evaluate(site, s)
    assert m["silent_violation_h"] == 0
    assert m["unserved_kwh"] == pytest.approx(0, abs=1e-6)
    assert s.mip_gap is None or s.mip_gap <= 0.0051
    assert all(md.endswith("BESS") for md in s.modes)


def test_forward_site_exposure_price_lowers_exposure():
    site = load_site(EXAMPLES / "forward_site.yaml")
    lo = evaluate(site, dispatch(site, horizon=48, lam=0.0, mip_rel_gap=1e-3))
    hi = evaluate(site, dispatch(site, horizon=48, lam=30.0, mip_rel_gap=1e-3))
    assert hi["exposure"] < lo["exposure"]
    assert hi["fuel_l"] >= lo["fuel_l"] - 1e-6


def test_sandia_case_loads_and_runs_a_day():
    site = load_site(EXAMPLES / "sandia_fob.yaml")
    assert len(site.generators) == 6 and site.dt_h == 0.25 and site.n == 4320 * 4
    day = site.window(0, 96)
    base = evaluate(day, sandia_dlc(day, use_battery=False))
    dlc = evaluate(day, sandia_dlc(day))
    opt = evaluate(day, dispatch(dataclasses.replace(day, fuel_model="affine"), mip_rel_gap=1e-3))
    assert dlc["generator_run_h"] <= base["generator_run_h"]
    assert opt["fuel_gal"] <= base["fuel_gal"]
    assert opt["low_load_h"] == 0
