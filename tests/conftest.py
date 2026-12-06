import copy
from pathlib import Path

import pytest

from hushgrid import site_from_dict

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples"

#: A fuel curve that is exactly affine on [0.25, 1]: fuel = 5 + p / 6 L/h for a 60 kW set.
LINEAR_CURVE = {"units": "l_per_h", "points": [[0.25, 7.5], [0.5, 10.0], [1.0, 15.0]]}


def base_dict(**over) -> dict:
    d = {
        "schema_version": "0.1",
        "name": "tiny",
        "time": {"step_h": 1.0, "horizon_h": 2.0},
        "generators": [{"id": "G1", "rated_kw": 60, "fuel_curve": copy.deepcopy(LINEAR_CURVE),
                        "min_load_fraction": 0.3}],
        "load": {"profile": {"constant": 30}},
        "costs": {"fuel_per_l": 1.0, "lambda_exposure": 0.0},
    }
    d.update(copy.deepcopy(over))
    return d


def make_site(**over):
    return site_from_dict(base_dict(**over))


@pytest.fixture
def tiny():
    return make_site()
