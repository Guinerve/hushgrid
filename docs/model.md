# hushgrid site model and dispatch formulation, schema version 0.1

This document defines the site file, the exposure index, the threat and reserve models, the MILP, the rule-based baselines, the metrics and the Python API.

## Scope boundary

Signature is treated only as something the site wants to reduce. hushgrid does not model sensors, detection probability, targeting or any observer's capability. The exposure index is a generic, parameterised proxy. It is not a detection model and makes no claim about real sensors. All of its parameters are illustrative and should be swept.

## Site file

A site file is YAML or JSON. Top-level keys:

| Key | Required | Meaning |
|---|---|---|
| `schema_version` | yes | `"0.1"`. Other values are rejected. |
| `name`, `description` | `name` | Used in reports. |
| `time` | yes | `step_h` (default 1.0; 0.25 for 15 min), `horizon_h` (a multiple of `step_h`), `start_hour` (local hour of day at interval 0). |
| `generators` | yes | List of sets. See below. |
| `pv` | no | `capacity_kw`, `profile` (per-kW output, 0 to 1), `curtailable` (default true), `id` (default `PV`), `basis`. |
| `battery` | no | See below. |
| `load` | yes | `profile` in kW, `basis`. |
| `ambient` | no | `temperature_c` and `background_dba` profiles, `basis`. Defaults 25 degC and 35 dBA. |
| `exposure` | no | Exposure parameters. See "Exposure index". |
| `threat` | no | Threat states and windows or a Markov chain. Default: one state `low` with weight 1. |
| `reserve` | no | Silent-period reserve. Default: off. |
| `costs` | no | See below. |
| `modes` | no | Declared operating modes. See "Operating modes". |
| `fuel_model` | no | `affine` (default) or `piecewise`. MILP only. |
| `low_load_metric_fraction` | no | Threshold for the low-load metric. Default 0.30. |
| `assumptions` | no | Strings copied into every report. |

### Profiles

Every time series is one of:

```yaml
{constant: 50}
{values: [..]}                    # one value per interval, repeated if shorter
{daily: [24 hourly values]}       # repeated each day, linear between hours
{csv: {path: load.csv, column: kw}}
{synthetic: {kind: load | pv | temperature | background, ...}}
```

The synthetic generators are in `hushgrid/profiles.py`. They are shapes for testing a dispatcher. They are not measured data, and reports label them as synthetic. A load profile can use `temperature_c: ambient` to drive its cooling term from the site's ambient temperature.

### Generators

| Field | Default | Meaning |
|---|---|---|
| `id` | | Set id. With `count: k`, the ids are `id1` to `idk`. |
| `rated_kw` | | Rating. |
| `fuel_curve` | | `points: [[load_fraction, rate], ...]`, `units: l_per_h` or `gal_per_h`, `basis`. A point `[0, 0]` means "off" and is ignored. |
| `min_load_fraction` | 0.30 | Minimum load while running (wet-stacking limit). Soft: see `costs.low_load_per_kwh`. |
| `max_load_fraction` | 1.0 | Maximum load while running. |
| `start_cost` | 0 | Cost per start. |
| `min_up_h`, `min_down_h` | 0 | Minimum up and down times. |
| `initial_on` | false | State before interval 0. |
| `source_lw_dba` | 98 | A-weighted sound power level for the acoustic sub-term. Illustrative. |

The fuel curve is used two ways. Reports always interpolate the published points (and extend the first segment below the first point as an idle-fuel estimate). The MILP uses a least-squares affine fit `F = a u + b p` on `[min_load, max_load]` (`fuel_model: affine`), or exact piecewise-linear segments with one binary per segment (`fuel_model: piecewise`). For the Sandia TQG curve the affine fit is `a = 0.86 gal/h`, `b = 0.0631 gal/kWh`.

### Battery

| Field | Default | Meaning |
|---|---|---|
| `id` | `BESS` | Source id (use the Faultline source id). |
| `energy_kwh`, `power_kw` | | Usable energy rating and discharge power. |
| `charge_power_kw` | `power_kw` | Charge power. |
| `round_trip_efficiency` | 0.9 | Split equally: `eta_c = eta_d = sqrt(RTE)`. |
| `soc_min`, `soc_max`, `soc_initial` | 0.1, 1.0, 0.5 | Fractions of `energy_kwh`. |
| `degradation_cost_per_kwh` | 0 | Cost per kWh discharged. |
| `exclusive_binary` | false | Forbid charging and discharging in the same interval with a binary. Needed only when PV cannot be curtailed. |
| `terminal` | `initial` | `initial`: end energy should be at least the start energy (soft, priced at `unserved_per_kwh`). `free`: no end condition. |

The battery is treated as grid-forming. A site with no battery must keep one set running in every non-silent interval.

### Costs

| Field | Default | Meaning |
|---|---|---|
| `fuel_per_l` | 1.0 | Cost per litre. The fully burdened cost is uncertain ($20 to $1,000 per US gallon in a 2010 Army statement); sweep it. |
| `lambda_exposure` | 0 | Price of one exposure-index unit. |
| `unserved_per_kwh` | 50 | Penalty for unserved load. |
| `reserve_shortfall_per_kwh` | 5 | Penalty per kWh below the reserve requirement, per interval. |
| `curtailment_per_kwh` | 0 | Penalty for curtailed PV. |
| `low_load_per_kwh` | 5 | Penalty per kWh a running set delivers below its minimum load. |

## Exposure index

Per interval `t`:

```
E[t] = W(threat[t], hour[t]) * dt * sum_g ( w_ac * A[g,t] * u[g,t]  +  w_th * C[t] * H[g,t] )
```

* `W = threat weight x time-of-day weight`. Threat weights come from `threat.states`. The time-of-day weight is `exposure.time_of_day_weight`: either 24 hourly values or `{night, day, night_start, night_end}`.
* **Acoustic sub-term** `A[g,t] = r_aud / r_ref`. `r_aud` is the distance at which a simple outdoor propagation proxy brings the set's A-weighted level down to the background floor plus a margin:

  ```
  L(r) = L_w - 20 log10(r) - 11 - alpha * r / 1000 - A_gr(r)
  A_gr(r) = max(0, 4.8 - (2 h_m / r) (17 + 300 / r))
  ```

  `L_w` is the set's sound power level, `alpha` a single broadband absorption coefficient in dB/km, and `A_gr` uses the form of the alternative A-weighted ground term in ISO 9613-2:1996 (used here as a documented shape, not as a conformant calculation). `r_aud` solves `L(r) = background + margin` by bisection. Refraction, wind, barriers, spectra and directivity are ignored. The background floor varies by hour (for example 45 dBA by day and 33 dBA at night), so the same set has a larger radius at night.
* **Thermal sub-term** `H[g,t]` is a first-order heat state:

  ```
  H[t] = a H[t-1] + (1 - a) q[t],   a = exp(-dt / tau),   q = idle * u + (1 - idle) * p / P_rated
  ```

  A set that has just stopped still has `H > 0` and still counts, decaying with time constant `tau`. `C[t] = max(min_contrast, 1 + k (T_ref - T_ambient))` makes a cold ambient count more.

Parameters and defaults (all illustrative):

| Parameter | Default | Where |
|---|---|---|
| `acoustic.weight` | 1.0 | `w_ac` |
| `acoustic.reference_radius_m` | 200 | `r_ref` |
| `acoustic.absorption_db_per_km` | 2.0 | `alpha` |
| `acoustic.ground_mean_height_m` | 1.5 | `h_m`; `ground_model: none` turns the ground term off |
| `acoustic.margin_db` | 0 | added to the background floor |
| `thermal.weight` | 1.0 | `w_th` |
| `thermal.tau_h` | 0.75 | cool-down time constant |
| `thermal.idle_heat_fraction` | 0.35 | share of full-load heat at zero output |
| `thermal.reference_temp_c`, `contrast_per_degc`, `min_contrast` | 25, 0.03, 0.3 | `C[t]` |
| generator `source_lw_dba` | 98 | about 70 dBA at 7 m under the spreading law above |

Summing radii over running sets is a proxy choice. It is not an acoustic sum of levels.

Every term is linear in `u` and `p`, so the MILP holds the index exactly. The MILP does not carry `H` as a variable. Because `H` is linear in the inputs, `sum_t th[t] H[t] = sum_tau K[tau] q[tau] + const`, with `K[tau] = (1 - a) sum_{t >= tau} th[t] a^(t - tau)`. The constant comes from the initial heat and does not change the choice.

## Threat model and reserve

`threat.kind: schedule` has a `default` state and `windows: [{start_h, duration_h, state, notice_h}]`. `threat.kind: markov` has `markov: {states, matrix, matrix_step_h, initial, seed}`. A state with `silent: true` forbids every set from running. For a step that is not a multiple of `matrix_step_h`, the matrix root comes from the matrix logarithm; a matrix without a valid root is rejected.

The reserve is a chance constraint on stored energy at the start of each non-silent interval:

```
P( S[t] - S_min >= X[t] ) >= p,     X[t] = sum_{k=t}^{t+D-1} max(0, L[k] - PV[k]) dt / eta_d
```

`D` is the silent-period length: fixed (`hours`), geometric (`mean_h`), or the sojourn time in the Markov chain's silent state. Optional net-load error: independent multiplicative normal with `load_sigma`.

Because the uncertainty is only on the right-hand side, the constraint is equivalent to `S[t] - S_min >= q_p(X[t])`. hushgrid computes the quantile in one of two ways (`reserve.method`):

* `quantile`, the deterministic equivalent. `X[t]` is non-decreasing in `D`, so with no load error `q_p(X[t]) = X[t](D_p)` exactly, where `D_p` is the p-quantile of `D`. For a geometric `D` with stay probability `s`, `D_p = ceil(ln(1 - p) / ln s)`. With load error it uses `D` at quantile `sqrt(p)` and a normal bound at quantile `sqrt(p)`; that is a valid, conservative bound, not the exact quantile.
* `scenario`: draw `n_scenarios` samples of `D` and the load errors and take the empirical p-quantile per interval. This estimates the exact quantile, with sampling error that falls as `n_scenarios` grows.

Reserve fields: `enabled`, `hours`, `probability`, `method`, `mean_h`, `load_sigma`, `n_scenarios`, `seed`, `states` (states where the reserve applies; default all non-silent states), `extra_kwh`. The constraint is soft: each kWh below it costs `reserve_shortfall_per_kwh`, and reports count the hours below it.

## MILP

Variables, per interval `t` and set (or block) `g`: on/off `u` (binary, or integer for an aggregated block), output `p`, start `v` and stop `w`, below-minimum `low`; battery charge `c`, discharge `d`, energy `S`; PV curtailment, unserved load, reserve shortfall; and, when modes are constrained, one binary per mode and interval.

Constraints:

* Balance: `sum_g p + d - c + PV - curtail + unserved = load`.
* Limits: `P_min u - low <= p <= P_max u`.
* Transitions: `u[t] - u[t-1] = v[t] - w[t]`.
* Minimum up and down time: `sum_{k=t-UT+1}^{t} v[k] <= u[t]` and `sum_{k=t-DT+1}^{t} w[k] <= N - u[t]`, plus the carry-over from the initial state.
* Battery: `S[t+1] = S[t] + (eta_c c - d / eta_d) dt`, `S_min <= S <= S_max`, optional exclusivity binary, soft terminal condition.
* Silent intervals: `u = 0`.
* Reserve: `S[t] + shortfall[t] >= S_min + R[t]`.
* Island: with no battery, at least one set runs in each non-silent interval.
* Modes (when constrained): exactly one allowed mode per interval; each set's `u` equals the sum of the mode binaries that include it; a mode without the battery forces `c = d = 0`; a mode without PV curtails all PV.

Objective:

```
sum_t [ fuel_per_l * dt * F[t] + lambda * E[t] + start costs + degradation
        + penalties (unserved, reserve shortfall, curtailment, low load) ]
```

**Identical sets.** When all sets are identical, the fuel model is affine and no modes are constrained, the sets are modelled as one block with an integer count. This is exact: fuel, starts and the exposure index depend only on the count and the total output, and the aggregated window constraints are the minimum up and down times for identical units. A first-in first-out assignment (start the set that has been off longest, stop the set that has been on longest) recovers a per-set schedule that meets them; a test checks this. It removes the symmetry between identical sets, which cut a 4-day solve from more than 60 s to 1 to 3 s.

**Solver.** `scipy.optimize.milp` (HiGHS). The default relative MIP gap is 0.5 % with a 60 s limit per solve. The achieved gap is stored in `Schedule.mip_gap` and reported. The LP bound of unit commitment with storage and fixed per-hour costs is weak, so proving a tight gap on long horizons is slow even when the schedule found is good.

**Receding horizon.** `run_mpc(site, horizon_h, commit_h)` re-solves every `commit_h` hours. It learns a scheduled window `notice_h` hours before it starts. With a Markov threat it sees only the current state and uses expected threat weights for future intervals. Each window aims to end at the site's starting battery energy. With `forecast_sigma > 0` the plan uses noisy load and PV forecasts and a real-time step balances the actual net load.

## Operating modes and the Faultline hook

Each interval of a `Schedule` names its operating mode (`schedule.modes[t]`, `schedule.interval(t).mode`).

* With no `modes:` in the site, a mode is named from the running sets and the battery, joined by `+` in site order, for example `G1+G3+BESS`. A battery-only interval is `BESS`. PV is in service in every automatic mode.
* With `modes: [{id, generators, battery, pv}]`, the dispatcher may enter only those modes and reports their ids. Give them the Faultline mode ids, and give sets, battery and PV the Faultline source ids.

`dispatch(site, horizon, allowed_modes=...)` restricts the choice further. `allowed_modes` is `None`, a list of mode names for every interval, or a list of lists (one per interval). A mode with no set and no battery is dropped because an island needs a grid-forming source. If a silent interval has no battery-only mode in its allowed list, the MILP is infeasible and `dispatch` raises `DispatchError`.

`hushgrid modes site.yaml` and `hushgrid.mode_table(site)` print the modes as Faultline-style `{id, sources}` entries. Build 5 is expected to do:

```python
from faultline import load_network, passing_modes      # build 5 only; hushgrid does not import it
ok = passing_modes(load_network("site_network.yaml"), include_mismatch=True)
sched = hushgrid.dispatch(site, horizon=48, allowed_modes=ok)
```

## Baselines

| Name | Rule |
|---|---|
| `sandia_dlc` | Headley et al. discrete-logic control: Force Provider tiers (add a set above 80 % of running nameplate, drop one below 40 %), battery availability dead-band between `S_L` and `S_P`, battery-only Tier 1 below 40 % of one set, battery discharges before an extra set is started, charges only when unavailable and below 80 %. `S_L` and `S_P` are not in the paper (defaults `soc_min` and 0.9). |
| `sandia_dlc_substitute` | The same, with the tier re-evaluated each interval so that an available battery can also replace a running set. The paper's text allows both readings. |
| `force_provider` | The Force Provider tiers with no storage (Sandia's baseline). |
| `call_6h` | CALL 25-1085 pattern: sets run in a fixed daily block (default 17:00 for 6 h) at up to 80 % load and charge the battery; the battery carries the rest; a low-SOC start rule keeps load served. |
| `load_following` | No storage. Each interval, the least-fuel set combination that carries the net load within its limits. PV is curtailed to keep a set at minimum load. |
| `diesel_24_7_reference` | Every set on all the time. Reference only: it inflates savings and is not a fair baseline. |

Every rule obeys silent windows. A rule pre-charges the battery when a known window is `precharge_h` away (default: the shortest window notice, else 6 h). This is a hushgrid addition to make the rules fairer.

## Metrics

`evaluate(site, schedule)` returns, among others: `fuel_l`, `fuel_gal`, `convoys` and `convoys_per_30d` (97,818 US gal per convoy, AEPI 2009), `aepi_casualties_fy2007` (0.026 Iraq and 0.042 Afghanistan per fuel convoy, FY2007 only, with `aepi_caveat`), `fbcf_usd_range`, `generator_run_h`, `generator_starts`, `low_load_h` (set-hours below 30 % load), `silent_h`, `silent_violation_h`, `exposure` (with acoustic and thermal parts), `reserve_shortfall_h`, `battery_cycles`, `pv_curtailed_kwh`, `renewable_fraction`, `unserved_kwh`. `objective_value(site, schedule, metrics, lam)` scores any schedule with the dispatch objective, using the published fuel curve.

## Python API

```python
from hushgrid import load_site, dispatch, run_mpc, evaluate, sweep, BASELINES, mode_table

site = load_site("examples/forward_site.yaml")
sched = dispatch(site, horizon=48, allowed_modes=None, lam=3.0)    # Schedule
sched.modes[0], sched.interval(0).mode, sched.mip_gap
m = evaluate(site, sched)
mpc = run_mpc(site, horizon_h=24, commit_h=1)
rows = sweep(site, lambdas=[0, 1, 3], reserve_hours=[0, 4])        # Pareto rows
rule = BASELINES["sandia_dlc"](site)
```

## Stability

`schema_version` changes when a field is removed or renamed, or when a meaning changes. New optional fields with defaults that keep old results unchanged may appear without a version change. The names exported from `hushgrid` are the public API.
