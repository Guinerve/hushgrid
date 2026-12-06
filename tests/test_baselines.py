import numpy as np
import pytest

from hushgrid import (
    BASELINES,
    call_pattern,
    diesel_24_7,
    evaluate,
    load_following,
    sandia_dlc,
)

from .conftest import LINEAR_CURVE, make_site

THREE = [{"id": "G", "count": 3, "rated_kw": 60, "fuel_curve": LINEAR_CURVE}]
BAT = {"energy_kwh": 60, "power_kw": 60, "round_trip_efficiency": 0.81, "soc_min": 0.2,
       "soc_max": 1.0, "soc_initial": 1.0}


def fp_site(values, **over):
    return make_site(time={"step_h": 1, "horizon_h": len(values)}, generators=THREE,
                     load={"profile": {"values": values}}, **over)


def test_force_provider_tiers_follow_80_and_40_percent():
    # 1 set starts; 50 kW > 48 kW (80 % of 60) -> 2 sets; 100 kW > 96 -> 3 sets;
    # 30 kW < 72 (40 % of 180) -> 2; 30 < 48 (40 % of 120) -> 1 set
    s = sandia_dlc(fp_site([40, 50, 100, 30]), use_battery=False)
    assert s.on.sum(axis=1).tolist() == [1, 2, 3, 1]
    assert s.method == "force_provider"
    assert s.balance_error_kw() < 1e-9


def test_dlc_tier1_battery_carries_small_load():
    s = sandia_dlc(fp_site([20, 20], battery=BAT))
    assert s.on.sum() == 0
    assert s.discharge == pytest.approx([20, 20])


def test_dlc_battery_defers_a_start():
    # one set at 80 % = 48 kW; 55 kW load -> battery covers 7 kW instead of a 2nd set
    s = sandia_dlc(fp_site([40, 55], battery=BAT))
    assert s.on.sum(axis=1).tolist() == [1, 1]
    assert s.discharge[1] == pytest.approx(7)


def test_dlc_charges_only_when_unavailable_and_recovers():
    bat = dict(BAT, soc_initial=0.2)  # at S_L: unavailable, must charge first
    s = sandia_dlc(fp_site([30] * 6, battery=bat))
    assert s.charge[0] == pytest.approx(48 - 30)  # up to 80 % of the running set
    assert s.soc[-1] > s.soc[0]


def test_dlc_substitute_reading_replaces_a_set():
    s_def = sandia_dlc(fp_site([60, 60, 60], battery=BAT))
    s_sub = sandia_dlc(fp_site([60, 60, 60], battery=BAT), variant="substitute")
    assert s_sub.on.sum() <= s_def.on.sum()
    with pytest.raises(ValueError):
        sandia_dlc(fp_site([60]), variant="other")


def test_call_pattern_runs_sets_only_in_the_block_when_battery_suffices():
    bat = {"energy_kwh": 1000, "power_kw": 200, "round_trip_efficiency": 0.9, "soc_min": 0.1,
           "soc_initial": 0.9}
    site = make_site(time={"step_h": 1, "horizon_h": 48}, generators=THREE,
                     load={"profile": {"constant": 20}}, battery=bat)
    s = call_pattern(site, blocks=[(17.0, 6.0)])
    hours = site.hours
    in_block = ((hours - 17) % 24) < 6
    assert not s.on[~in_block].any()
    assert s.on[in_block].any(axis=1).all()
    assert evaluate(site, s)["unserved_kwh"] == 0


def test_load_following_picks_least_fuel_combination_without_storage():
    g2 = {"id": "S", "rated_kw": 30, "fuel_curve": {"points": [[0.5, 5.0], [1.0, 7.5]]}}
    site = make_site(time={"step_h": 1, "horizon_h": 3},
                     generators=[{"id": "L", "rated_kw": 60, "fuel_curve": LINEAR_CURVE}, g2],
                     load={"profile": {"values": [20, 50, 80]}})
    s = load_following(site)
    assert s.modes == ["S", "L", "L+S"]
    assert s.discharge.sum() == 0


def test_diesel_24_7_runs_everything_and_light_loads_sets():
    site = fp_site([30, 30])
    s = diesel_24_7(site)
    assert s.on.all()
    assert evaluate(site, s)["low_load_h"] == 6.0  # 10 kW each, below 18 kW


@pytest.mark.parametrize("name", list(BASELINES))
def test_every_baseline_obeys_silent_windows(name):
    site = make_site(
        time={"step_h": 1, "horizon_h": 6}, generators=THREE,
        load={"profile": {"constant": 30}},
        battery={"energy_kwh": 200, "power_kw": 100, "soc_initial": 0.8},
        threat={"states": {"low": {}, "emcon": {"silent": True}},
                "windows": [{"start_h": 2, "duration_h": 2, "state": "emcon"}]},
    )
    s = BASELINES[name](site)
    m = evaluate(site, s)
    assert m["silent_violation_h"] == 0
    assert not s.on[2:4].any()
    assert s.balance_error_kw() < 1e-6
    if name == "force_provider":
        assert m["unserved_kwh"] == pytest.approx(60)  # no storage: the silent hours go dark
    else:
        assert np.all(s.soc >= 0.1 * 200 - 1e-6)
