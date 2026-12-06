"""hushgrid: signature-aware dispatch for a PV, battery and diesel microgrid.

Public API::

    from hushgrid import load_site, dispatch, run_mpc, evaluate, sweep, BASELINES
    site = load_site("examples/forward_site.yaml")
    sched = dispatch(site, horizon=48, allowed_modes=["G1+BESS", "BESS"])
    sched.interval(0).mode       # the operating mode of interval 0
    evaluate(site, sched)        # fuel, convoys, run time, low-load hours, silent hours, exposure

The exposure index is an illustrative proxy. It is not a detection model.
"""

from .baselines import BASELINES, call_pattern, diesel_24_7, load_following, sandia_dlc
from .dispatch import DispatchError, InitialState, dispatch
from .metrics import evaluate, exposure_series, objective_value
from .modes import auto_mode_name, faultline_sources, mode_table, mode_universe
from .mpc import run_mpc
from .pareto import sweep
from .schedule import Interval, Schedule
from .site import Battery, Generator, ModeDef, Site, load_site, site_from_dict

__version__ = "0.1.0"

__all__ = [
    "BASELINES",
    "Battery",
    "DispatchError",
    "Generator",
    "InitialState",
    "Interval",
    "ModeDef",
    "Schedule",
    "Site",
    "auto_mode_name",
    "call_pattern",
    "diesel_24_7",
    "dispatch",
    "evaluate",
    "exposure_series",
    "faultline_sources",
    "load_following",
    "load_site",
    "mode_table",
    "mode_universe",
    "objective_value",
    "run_mpc",
    "sandia_dlc",
    "site_from_dict",
    "sweep",
]
