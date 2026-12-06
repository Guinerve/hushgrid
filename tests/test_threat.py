import math

import numpy as np
import pytest

from hushgrid.threat import (
    MarkovChain,
    ReserveSpec,
    ThreatModel,
    ThreatState,
    Window,
    geometric_quantile_steps,
    reserve_requirement,
)

STATES = {
    "low": ThreatState("low", 1.0),
    "high": ThreatState("high", 5.0),
    "emcon": ThreatState("emcon", 10.0, silent=True),
}


def markov(stay=0.8):
    m = ((0.9, 0.08, 0.02), (0.2, 0.7, 0.1), (1 - stay, 0.0, stay))
    return ThreatModel(STATES, "markov", "low", (), MarkovChain(("low", "high", "emcon"), m))


def test_geometric_quantile_by_hand():
    # P(D <= k) = 1 - 0.8^k >= 0.9  ->  k >= ln 0.1 / ln 0.8 = 10.32  ->  11
    assert geometric_quantile_steps(0.8, 0.9) == 11
    assert 1 - 0.8**11 >= 0.9 > 1 - 0.8**10


def test_fixed_hours_reserve_by_hand():
    spec = ReserveSpec(hours=4, probability=1.0)
    r = reserve_requirement(spec, None, np.full(10, 10.0), 1.0, 0.9)
    assert r.required_kwh == pytest.approx(np.full(10, 40 / 0.9))
    assert r.duration_steps == 4


def test_reserve_ignores_pv_surplus_and_pads_past_the_end():
    net = np.array([10.0, -5.0, 10.0])
    r = reserve_requirement(ReserveSpec(hours=2), None, net, 1.0, 1.0)
    # t=0: 10 + 0; t=1: 0 + 10; t=2: 10 + (padded repeat of the series) 10
    assert r.required_kwh.tolist() == pytest.approx([10.0, 10.0, 20.0])


def test_markov_quantile_uses_silent_sojourn():
    tm = markov(stay=0.8)
    r = reserve_requirement(ReserveSpec(probability=0.9), tm, np.full(5, 1.0), 1.0, 1.0)
    assert r.duration_steps == 11
    assert r.required_kwh[0] == pytest.approx(11.0)


def test_scenario_method_estimates_the_same_quantile():
    tm = markov(stay=0.8)
    net = np.full(6, 1.0)
    q = reserve_requirement(ReserveSpec(probability=0.9), tm, net, 1.0, 1.0)
    s = reserve_requirement(ReserveSpec(probability=0.9, method="scenario", n_scenarios=4000,
                                        seed=1), tm, net, 1.0, 1.0)
    assert s.required_kwh[0] == pytest.approx(q.required_kwh[0], abs=1.0)
    # empirical coverage of the quantile is at least p
    d = s.samples["durations_steps"]
    assert np.mean(d <= q.duration_steps) >= 0.89


def test_load_error_bound_is_conservative():
    net = np.full(24, 10.0)
    spec_q = ReserveSpec(hours=6, probability=0.9, load_sigma=0.2)
    spec_s = ReserveSpec(hours=6, probability=0.9, load_sigma=0.2, method="scenario",
                         n_scenarios=4000, seed=2)
    q = reserve_requirement(spec_q, None, net, 1.0, 1.0)
    s = reserve_requirement(spec_s, None, net, 1.0, 1.0)
    assert np.all(q.required_kwh >= s.required_kwh - 1e-9)


def test_scheduled_window_known_only_after_notice():
    tm = ThreatModel(STATES, "schedule", "low", (Window(10, 2, "emcon", notice_h=3),))
    assert "emcon" not in tm.scheduled_path(12, 1.0, known_at_h=6)
    assert tm.scheduled_path(12, 1.0, known_at_h=7)[10:12] == ["emcon", "emcon"]
    assert tm.scheduled_path(12, 1.0)[9:12] == ["low", "emcon", "emcon"]


def test_markov_sub_step_matrix_composes():
    from scipy.linalg import expm

    q = np.array([[-0.2, 0.15, 0.05], [0.3, -0.4, 0.1], [0.5, 0.1, -0.6]])
    p = expm(q)  # embeddable by construction
    mc = MarkovChain(("low", "high", "emcon"), tuple(map(tuple, p)))
    half = mc.matrix_for(0.5)
    assert half.sum(axis=1) == pytest.approx(np.ones(3))
    assert half @ half == pytest.approx(p, abs=1e-9)
    assert mc.matrix_for(2.0) == pytest.approx(p @ p)


def test_markov_sub_step_refuses_a_matrix_without_a_root():
    with pytest.raises(ValueError, match="no valid Markov root"):
        markov().markov.matrix_for(0.5)


def test_markov_sampling_is_seeded_and_expectation_converges():
    tm = markov()
    assert tm.sample_path(50, 1.0, seed=3) == tm.sample_path(50, 1.0, seed=3)
    w = tm.expected_weights(400, 1.0, "emcon")
    assert w[0] == 10.0
    p = np.asarray(tm.markov.matrix)
    vals, vecs = np.linalg.eig(p.T)
    pi = np.real(vecs[:, np.argmin(abs(vals - 1))])
    pi = pi / pi.sum()
    assert w[-1] == pytest.approx(pi @ np.array([1.0, 5.0, 10.0]), rel=1e-6)


def test_silent_self_transition():
    assert markov(0.75).silent_self_transition(1.0) == pytest.approx(0.75)
    assert math.isclose(markov(0.75).silent_self_transition(2.0),
                        np.linalg.matrix_power(np.asarray(markov(0.75).markov.matrix), 2)[2, 2])
