import numpy as np
import pytest

from hushgrid.constants import L_PER_GAL
from hushgrid.fuel import FuelCurve

SANDIA = ((0.0, 0.0), (0.25, 1.86), (0.5, 2.66), (0.75, 3.73), (1.0, 4.66))


def tqg():
    return FuelCurve(60.0, SANDIA, units="gal_per_h")


def test_interpolates_published_points_exactly():
    c = tqg()
    for frac, gal in SANDIA[1:]:
        assert c.rate_l_per_h(frac * 60) == pytest.approx(gal * L_PER_GAL)


def test_zero_point_means_off_and_is_ignored():
    assert len(tqg().points) == 4


def test_extrapolates_first_segment_below_first_point():
    # slope 25-50 % is 0.8 gal/h per 15 kW; at 0 kW: 1.86 - 0.8 = 1.06 gal/h (idle estimate)
    assert tqg().rate_l_per_h(0.0) == pytest.approx(1.06 * L_PER_GAL)


def test_affine_fit_matches_hand_least_squares():
    # Hand fit on (15, 1.86), (30, 2.66), (45, 3.73), (60, 4.66):
    # slope = 71.025 / 1125 = 0.063133 gal/kWh; intercept = 3.2275 - slope * 37.5 = 0.86 gal/h
    a, b = tqg().affine(0.25, 1.0)
    assert a / L_PER_GAL == pytest.approx(0.86, abs=1e-3)
    assert b / L_PER_GAL == pytest.approx(71.025 / 1125, rel=1e-6)


def test_affine_fit_is_exact_for_a_linear_curve():
    c = FuelCurve(60.0, ((0.25, 7.5), (0.5, 10.0), (1.0, 15.0)))
    a, b = c.affine(0.3, 1.0)
    assert a == pytest.approx(5.0)
    assert b == pytest.approx(1 / 6)


def test_segments_cover_range_with_interior_breakpoints():
    segs = tqg().segments(0.4, 0.8)
    assert [(lo, hi) for lo, hi, _ in segs] == [(24.0, 30.0), (30.0, 45.0), (45.0, 48.0)]
    # slopes follow the curve: 0.8/15 and 1.07/15 gal/kWh
    assert segs[0][2] / L_PER_GAL == pytest.approx(0.8 / 15)
    assert segs[1][2] / L_PER_GAL == pytest.approx(1.07 / 15)


def test_specific_consumption_is_worse_at_low_load():
    c = tqg()
    sfc = c.specific_l_per_kwh(np.array([15.0, 60.0]))
    assert sfc[0] > sfc[1]


@pytest.mark.parametrize("pts", [((0.5, 1.0),), ((0.5, 1.0), (0.4, 2.0)), ((0.5, -1), (1, 2))])
def test_rejects_bad_curves(pts):
    with pytest.raises(ValueError):
        FuelCurve(60.0, pts)
