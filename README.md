# hushgrid

hushgrid dispatches a remote-site microgrid with PV, a battery and diesel generators. It trades fuel against battery reserve and a parameterised exposure index under a threat state that changes with time. Each interval of the schedule names the operating mode it uses, so a protection checker such as Faultline (build 1 of this series, a separate repository) can limit the dispatcher to verified modes.

Version 0.1. MIT licence. Python 3.11 or later. Dependencies: numpy, scipy (HiGHS MILP solver) and pyyaml.

## Scope boundary

The site wants to reduce its signature, and hushgrid treats signature only in that sense. It does not model sensors, detection probability, targeting or any observer. The exposure index is a generic proxy: generator run time weighted by threat state, time of day and ambient conditions, with an acoustic sub-term and a thermal sub-term. **The exposure index is not a detection model and makes no claim about real sensors.** Every parameter is illustrative and should be swept. No classified or operational data is used.

## What it does

* **Site model** (YAML). Diesel sets with a published-style fuel curve, minimum load (default 30 %), start cost and minimum up and down times. PV, a battery, a load profile, ambient temperature and a background noise floor. Steps of 1 h or less (15 min works).
* **Exposure index.** Per interval: the sum over running sets of `weight(threat, hour) x (acoustic + thermal)`. The acoustic sub-term is an audible-radius-style number from source level, spherical spreading, atmospheric absorption and a ground term, compared with the background floor. The thermal sub-term is a first-order heat state with a cool-down time constant, so a set that has just stopped still counts.
* **Threat model.** Scheduled emission-control (silent) windows with optional notice, or a Markov chain over threat states. A silent state forbids every set from running.
* **Chance-constrained reserve.** The battery must hold enough energy to carry a silent period of length `T` with probability `p`. hushgrid uses the exact deterministic equivalent (the p-quantile of the silent-period length) or a scenario estimate of the same quantile.
* **Dispatcher.** A MILP over a horizon: unit commitment with minimum load, minimum up and down times and start costs; battery energy; PV curtailment; load balance; the reserve. Objective: fuel cost plus `lambda x exposure`, plus optional start and battery costs. A receding-horizon runner re-solves as information arrives.
* **Pareto front** of fuel against exposure against reserve, from a sweep of `lambda` and the reserve requirement.
* **Baselines.** Sandia's discrete-logic controller (DLC), CALL's "generators about 6 h per day with batteries" pattern, and a well-sized load-following fleet. A 24/7 diesel run appears only as a labelled reference, because it inflates savings.
* **Metrics.** Litres; convoy equivalents (97,818 US gal per convoy, AEPI 2009); AEPI FY2007 casualty factors with their context; set-hours below 30 % load; silent hours; the exposure index; reserve shortfall; unserved energy.

## Quick start

```sh
git clone <this repository> hushgrid && cd hushgrid
uv sync
uv run hushgrid run examples/forward_site.yaml          # optimise, write JSON, CSV and Markdown
uv run hushgrid baseline examples/forward_site.yaml     # rules and the optimiser side by side
uv run hushgrid pareto examples/forward_site.yaml       # lambda x reserve sweep
uv run hushgrid modes examples/forward_site.yaml        # Faultline-style mode table
```

Output goes to `hushgrid-out/`. Add `--mpc` for the receding-horizon runner and `--plot` for a PNG (install the extra with `uv sync --extra plot`).

From Python:

```python
from hushgrid import load_site, dispatch, evaluate

site = load_site("examples/forward_site.yaml")
sched = dispatch(site, horizon=48, allowed_modes=None, lam=3.0)
sched.interval(0).mode        # "G1+BESS"
evaluate(site, sched)["fuel_l"], sched.mip_gap
```

## Example result

`examples/forward_site.yaml` is an illustrative site: three 60 kW sets with the Sandia TQG fuel curve, 120 kW of PV, a 400 kWh / 120 kW battery, 4 days at 1 h steps, two silent windows (6 h and 5 h) and one elevated-threat night, and a 4 h reserve. Load, PV and weather are synthetic. `hushgrid baseline` gives (lambda 3):

| Metric | Sandia DLC | CALL 6 h/day | Load-following | hushgrid MILP |
|---|---|---|---|---|
| Fuel (L) | 1,167 | 1,221 | 1,195 | 1,097 |
| Generator run time (set-hours) | 85 | 85 | 100 | 64 |
| Set-hours below 30 % load | 0 | 0 | 0 | 0 |
| Silent hours (no set running) | 23 | 60 | 11 | 34 |
| Exposure index (illustrative) | 335.6 | 291.3 | 308.9 | 206.8 |
| Hours below the reserve requirement | 21 | 43 | 36 | 2 |
| Unserved energy (kWh) | 0 | 0 | 114 | 0 |

The MILP solved to a 0.5 % gap in about 3 s. The 24/7 reference used 1,652 L and ran sets below 30 % load for 213 set-hours. The Force Provider baseline without storage left 452 kWh unserved in the silent windows.

The Pareto sweep (`hushgrid pareto`, no reserve) shows where the cheap exposure reduction is. Moving `lambda` from 0 to 0.3 cuts the exposure index from 286 to 182 (36 %) for 7 L more fuel (0.6 %). Going on to `lambda` 30 cuts it to 155 for 26 L more fuel in total. A 4 h reserve raises exposure at lambda 3 from 159 to 207 for under 1 % more fuel. An 8 h reserve is more than the battery can hold at night: the dispatcher misses it for 55 to 58 of 96 hours, burns about 100 L more and scores higher on exposure.

## Validation

Details, assumptions and full tables are in [docs/validation.md](docs/validation.md).

**Sandia FOB.** The case from Headley, Schenkman and Rosewater (SAND2019-13719C) was rebuilt from the paper: six 60 kW TQGs, the published fuel curve, 180 days, a 30 kWh / 60 kW battery at 76.87 % round trip, no PV. The measured load is not public. A synthetic load was calibrated so that the no-storage baseline matches the paper's 27,018 gal and 8,659 TQG-hours, so the baseline match is not a test; the reductions are.

| | Fuel cut | Paper | Run-time cut | Paper |
|---|---|---|---|---|
| MILP (piecewise fuel, as in the paper) | 3.28 % | 3.84 % | 21.01 % | 23.28 % |
| DLC, literal reading | 1.13 % | 3.28 % | 6.98 % | 18.21 % |
| DLC, tier re-evaluation reading | 2.24 % | 3.28 % | 18.07 % | 18.21 % |

The paper's DLC text allows two readings, so both are reported. The MILP cycles the battery more than the paper's (521 against 290 cycles).

**Optimiser against rules.** Sandia found that optimisation beats rules by only about 1 % on fuel. The report behind this project argued that optimisation earns its place only when exposure and reserve enter the objective. On the example site, with every rule tuned with hindsight, the receding-horizon MILP's advantage was -1.1 % on fuel alone, 4 % with silent windows, 10 to 25 % as the exposure price rose from 1 to 10, and 14 to 26 % with a 4 h reserve. On a Markov threat the mean advantage over five paths was 29 %. The hypothesis holds in this example. The size of the gain depends on illustrative parameters.

**Diesel-off.** On a civilian remote-community-style site, diesel-off hours are zero without a battery and reach 62 % with a 500 kWh battery (more storage adds little). Without storage, a 10 % minimum load raises the solar share from 28.7 % to 38.1 %. Both match the King Island and NT SETuP summaries at a qualitative level. The site has no wind, so it cannot show King Island's multi-day diesel-off periods.

`uv run pytest -q` runs 71 tests in about 3 s, including hand-checked MILP cases and a brute-force optimality check.

## Limits

* The exposure index is illustrative. It is not a detection model. Its parameters have no empirical basis and should be swept.
* Loads are synthetic. They are not military data. PV is a synthetic clear-sky shape.
* The fuel curve is the Sandia 60 kW TQG curve. Other sets need their own curves.
* The acoustic term ignores spectra, wind, refraction, barriers and directivity, and sums radii over sets as a proxy.
* The battery is a single energy store with a constant efficiency. There is no network model, no voltage or frequency limits and no protection check inside hushgrid.
* The MILP default gap is 0.5 %. The achieved gap is reported with every schedule.
* AEPI casualty factors are for FY2007, in Iraq and Afghanistan only. hushgrid reports them only with that context.

## How it connects to Faultline (build 5)

Turning sets off is how hushgrid lowers exposure. It also leaves an inverter-only island, where fault current is low and protection is weakest, and the dispatcher does this most when the threat is high. The fix is to let hushgrid choose only modes that Faultline has verified.

The hook is already in place. Every interval names its mode. Declared modes (`modes:` in the site file) carry Faultline mode ids, and the set, battery and PV ids are the Faultline source ids. `dispatch(site, horizon, allowed_modes=...)` takes one list of allowed modes, or one list per interval. Build 5 will pass Faultline's verified modes:

```python
ok = faultline.passing_modes(faultline.load_network("site_network.yaml"), include_mismatch=True)
sched = hushgrid.dispatch(site, horizon=48, allowed_modes=ok)
```

hushgrid does not import Faultline. `hushgrid modes site.yaml` prints the modes as Faultline-style `{id, sources}` entries to help build the network file.

## Documentation

* [docs/model.md](docs/model.md): site file, exposure index, threat and reserve, MILP formulation, modes, baselines, metrics, Python API.
* [docs/validation.md](docs/validation.md): Sandia reproduction, optimiser against rules, diesel-off comparison, test coverage.
