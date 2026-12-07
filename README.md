# hushgrid

Dispatches a remote PV, battery and diesel microgrid. It trades fuel against generator exposure and a battery reserve for silent periods, and names the operating mode of every interval.

[![CI](https://github.com/Guinerve/hushgrid/actions/workflows/ci.yml/badge.svg)](https://github.com/Guinerve/hushgrid/actions/workflows/ci.yml) [![Licence: MIT](https://img.shields.io/badge/licence-MIT-blue.svg)](LICENSE) [![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml) [![Status: research prototype](https://img.shields.io/badge/status-research%20prototype-lightgrey.svg)](#limits)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/hero-dispatch-timeline-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="assets/hero-dispatch-timeline-light.svg">
  <img alt="Four-day timeline of the example site. Top: load and PV, with two silent windows and one elevated-threat night shaded. Middle: generator run bands. The Sandia rule runs one or two sets most of the time; the hushgrid MILP runs one set in shorter blocks. Bottom: battery energy. The MILP stays above the reserve floor except for 2 hours; the rule falls below it for 21 hours." src="assets/hero-dispatch-timeline-light.svg">
</picture>

*On the example site at λ 3, the MILP burns 1,097 L against 1,167 L for Sandia's rule at its default settings (6 % less). It scores 207 against 336 on the exposure index (38 % lower) and has 34 silent hours against 23. Dark bands are silent windows and the light band is an elevated-threat night. Load, PV and every exposure parameter are synthetic or illustrative.*

> [!IMPORTANT]
> **The exposure index is an illustrative proxy, not a detection model.** hushgrid treats signature only as something the site wants to reduce. It does not model sensors, detection probability, observers or targeting, and it uses no classified or operational data. See [Scope and ethics](#scope-and-ethics).

## Why

Remote sites get their fuel by road, and fuel convoys cost lives. For FY2007 the Army Environmental Policy Institute counted 0.026 casualties per fuel convoy in Iraq and 0.042 in Afghanistan, for a 16-truck convoy of 97,818 US gal ([AEPI 2009](https://web.archive.org/web/2013id_/http://www.aepi.army.mil/docs/whatsnew/SMP_Casualty_Cost_Factors_Final1-09.pdf)). These factors cover one year in two theatres, and hushgrid reports them only with that context.

Generators also run badly. In 2025 an Army brigade found that its 15 kW and 30 kW sets "often operate at less than 10% capacity", which wastes fuel and makes "unnecessary heat and audible signatures". Batteries cut run time to about 6 h per day ([CALL 25-1085](https://www.army.mil/article/287897)). CALL's 2026 Ukraine report says "generators are vulnerable to detection" ([CALL 26-1116](https://www.army.mil/article/291199/powering_the_front_tactical_energy_delivery_and_management_in_the_ukraine_war), web summary only). The National Academies say the "power supply signature and suppression needs to be better understood and established in a realistic warfighting model" ([NASEM 2021, ch. 7](https://www.nationalacademies.org/read/26052/chapter/10)).

Sandia found that on fuel alone an optimiser beats good rules by only about 1 % ([Headley et al., SAND2019-13719C](https://www.osti.gov/servlets/purl/1643251)). hushgrid tests the next question: does optimisation earn its place once exposure and a silent-period reserve are in the objective? On the example site it gains 10 to 26 % against rules tuned with hindsight. The size of that gain depends on illustrative parameters.

## What it does

| Part | What it does |
|---|---|
| Site model | YAML. Diesel sets with a published fuel curve, a 30 % minimum load, start cost and minimum up and down times; PV; a battery; load; ambient temperature; a background noise floor. Steps of 1 h or less. |
| Threat model | Scheduled silent windows with notice, or a Markov chain over threat states. A silent state forbids every set from running. |
| Exposure index | An illustrative proxy: an acoustic audible-radius term plus a first-order heat state, weighted by threat state and time of day. Linear in the dispatch variables. |
| Silent-period reserve | A chance constraint: the battery must carry a silent period of length T with probability p. Exact p-quantile, or a scenario estimate. |
| Dispatcher | A MILP over the horizon (scipy HiGHS): unit commitment, battery, PV curtailment, reserve. A receding-horizon runner re-solves as windows are announced. |
| Operating modes | Every interval names its mode, for example `G1+BESS`. `allowed_modes` limits the dispatcher to a given list, such as the modes Faultline has verified. |
| Pareto sweep | Fuel against exposure against reserve, over a grid of λ and reserve hours. |
| Baselines | Sandia's discrete-logic controller (two readings), CALL's "6 h per day with batteries" pattern, load-following, Force Provider tiers. A 24/7 diesel run is a labelled reference only, because it inflates savings. |
| Metrics | Litres, convoy equivalents, AEPI factors with their FY2007 context, set-hours below 30 % load, silent hours, exposure, reserve shortfall, unserved energy. |

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/pipeline-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="assets/pipeline-light.svg">
  <img alt="Six-step pipeline: site YAML, threat model, exposure proxy, silent-period reserve, MILP or MPC, schedule with a mode name per interval and metrics. An optional dashed input feeds Faultline's verified modes into the MILP as allowed_modes." src="assets/pipeline-light.svg">
</picture>

The MILP minimises fuel cost plus priced exposure, starts, battery wear and penalties:

$$\min \sum_{t} \Big[ c_f \Delta t \sum_g F_g(u_{g,t}, p_{g,t}) + \lambda W_t \Delta t \sum_g \big( w_{ac} A_{g,t} u_{g,t} + w_{th} C_t H_{g,t} \big) + c_s \sum_g v_{g,t} + c_d d_t + \text{penalties}_t \Big]$$

$u$ is on/off, $p$ is output and $v$ is a start. $F$ is the fuel curve (an affine fit, or exact piecewise segments). $W_t$ is the threat weight times the time-of-day weight. $A_{g,t}$ is the distance at which the set's level falls to the background floor, divided by a reference radius. $H_{g,t}$ is a heat state that decays with time constant τ after the set stops, and $C_t$ scales it with ambient temperature. Every term is linear, so the MILP holds the index exactly. The reserve constraint is $S_t - S_{min} \ge q_p(X_t)$, where $X_t$ is the battery energy needed to carry the net load through a silent period that starts at $t$. Full formulation: [docs/model.md](docs/model.md).

This excerpt from [`examples/forward_site.yaml`](examples/forward_site.yaml) defines the sets, the threat windows and the reserve:

```yaml
generators:
  - id: G
    count: 3                    # G1, G2, G3
    rated_kw: 60
    fuel_curve:
      units: gal_per_h
      points: [[0.25, 1.86], [0.50, 2.66], [0.75, 3.73], [1.00, 4.66]]   # Sandia 60 kW TQG
    min_load_fraction: 0.30
    min_up_h: 2
    source_lw_dba: 98           # illustrative

threat:
  kind: schedule
  states:
    low: {weight: 1.0}
    elevated: {weight: 4.0}
    emcon: {weight: 10.0, silent: true}
  windows:
    - {start_h: 22, duration_h: 6, state: emcon, notice_h: 4}

reserve: {enabled: true, hours: 4, probability: 1.0, method: quantile}
costs: {fuel_per_l: 1.5, lambda_exposure: 3.0}
```

<details>
<summary>The exposure proxy in two curves</summary>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/exposure-proxy-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="assets/exposure-proxy-light.svg">
  <img alt="Left: level against distance for one set of 98 dBA sound power, crossing the 45 dBA day floor at 78 m and the 33 dBA night floor at 277 m. Right: heat state of a set that runs 3 h at half load and then stops; 1 h after the stop it is still at 26 % of its running value." src="assets/exposure-proxy-light.svg">
</picture>

*With the example's illustrative parameters, the same set has a radius of 78 m against the 45 dBA day floor and 277 m against the 33 dBA night floor, so night running counts more. A set that has stopped still counts: 1 h later its heat state is 26 % of its running value (τ 0.75 h). The propagation proxy ignores spectra, wind, refraction, barriers and directivity.*

</details>

## Quick start

You need [uv](https://docs.astral.sh/uv/) and Python 3.11 or later.

```sh
git clone https://github.com/Guinerve/hushgrid
cd hushgrid
uv sync
uv run hushgrid run examples/forward_site.yaml        # optimise; write JSON, CSV and Markdown
uv run hushgrid baseline examples/forward_site.yaml   # the rules and the optimiser side by side
uv run hushgrid pareto examples/forward_site.yaml     # λ x reserve sweep (about 45 s)
uv run hushgrid modes examples/forward_site.yaml      # Faultline-style mode table
```

Output goes to `hushgrid-out/`. Add `--mpc` for the receding-horizon runner. Add `--plot` for a PNG, after `uv sync --extra plot`.

From Python:

```python
from hushgrid import load_site, dispatch, evaluate

site = load_site("examples/forward_site.yaml")
sched = dispatch(site, horizon=48, allowed_modes=None, lam=3.0)
sched.interval(0).mode        # "G1+BESS"
evaluate(site, sched)["fuel_l"], sched.mip_gap
```

## Example output

```
$ uv run hushgrid run examples/forward_site.yaml
# hushgrid run (milp, lambda 3): forward-site

Horizon 96 h (4 days), step 1 h. 3 generator(s), PV 120 kW, battery 400 kWh / 120 kW.

| Metric | milp |
|---|---|
| Fuel (L, published curve) | 1,097 |
| Convoy equivalents per 30 days | 0.0222 |
| Generator run time (set-hours) | 64.0 |
| Set-hours below the low-load threshold | 0.0 |
| Silent hours (no set running) | 34.0 |
| Exposure index | 206.83 |
| Hours below the reserve requirement | 2.0 |
| Unserved energy (kWh) | 0.0 |

Modes used: `BESS`, `G1+BESS`, `G1+G2+BESS`, `G2+BESS`, `G3+BESS`.
...
$ head -4 hushgrid-out/forward-site.schedule.csv | cut -d, -f1,4,5,7,10,11
t,mode,threat,load_kw,battery_kw,soc_start_kwh
0,G1+BESS,low,42.0,-18.0,240.0
1,G1+BESS,low,42.0037,-17.9963,256.8855
2,G1+BESS,low,42.8885,-16.6505,273.7676
```

Every report ends with labels: the exposure index is a proxy, the loads and PV are synthetic, and the AEPI factors are for FY2007 only.

<details>
<summary>All baselines on the same site (<code>hushgrid baseline</code>, λ 3)</summary>

| Metric | Sandia DLC | CALL 6 h/day | Load-following | hushgrid MILP |
|---|---|---|---|---|
| Fuel (L) | 1,167 | 1,221 | 1,195 | 1,097 |
| Generator run time (set-hours) | 85 | 85 | 100 | 64 |
| Set-hours below 30 % load | 0 | 0 | 0 | 0 |
| Silent hours (no set running) | 23 | 60 | 11 | 34 |
| Exposure index (illustrative) | 335.6 | 291.3 | 308.9 | 206.8 |
| Hours below the reserve requirement | 21 | 43 | 36 | 2 |
| Unserved energy (kWh) | 0 | 0 | 114 | 0 |

The MILP solved to a 0.5 % gap in about 3 s. The 24/7 reference used 1,652 L and ran sets below 30 % load for 213 set-hours. The Force Provider tiers without storage left 452 kWh unserved in the silent windows. These rules use default settings; the [validation](#validation) compares against rules tuned with hindsight.

</details>

## Validation

Details, assumptions and full tables are in [docs/validation.md](docs/validation.md). The last column says how independent each check is.

| Check | Reference | hushgrid | Kind |
|---|---|---|---|
| Sandia FOB, no-storage baseline | 27,018 gal, 8,659 TQG-h | 27,018 gal, 8,659 h | calibrated: the synthetic load was fitted to these totals |
| Sandia FOB, MILP cuts | 3.85 % fuel, 23.28 % run time | 3.28 %, 21.01 % | independent of the fit, but on a synthetic load |
| Sandia FOB, rule (DLC) cuts | 3.28 % fuel, 18.21 % run time | literal reading 1.13 %, 6.98 %; tier re-evaluation 2.24 %, 18.07 % | independent of the fit; the paper's rule text allows both readings |
| Sandia FOB, battery cycles (MILP) | 290 | 521 | does not match: neither objective has a degradation cost |
| Optimiser against tuned rules | Sandia: about 1 % on fuel alone | -1.1 % on fuel alone; 10 to 26 % with exposure or reserve priced; 29 % mean on a Markov threat | hypothesis test on a synthetic site; the size depends on illustrative parameters |
| Diesel-off, civilian site | King Island and NT SETuP summaries | 0 % diesel-off hours with no battery, 62 % with 500 kWh; a 10 % minimum load raises the solar share from 28.7 % to 38.1 % | qualitative only |
| Unit tests | Hand calculations, closed forms, brute-force enumeration | 71 tests pass in about 3 s | independent (known answers) |

Paper cuts are computed from the totals in its Table II. The MILP fuel cut is 3.846 %, which docs/validation.md truncates to 3.84 %.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/sandia-reproduction-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="assets/sandia-reproduction-light.svg">
  <img alt="Paired bars, paper against hushgrid. Fuel cut: DLC literal 3.28 against 1.13 %, DLC tier re-evaluation 3.28 against 2.24 %, MILP 3.85 against 3.28 %. Run-time cut: 18.21 against 6.98 %, 18.21 against 18.07 %, 23.28 against 21.01 %." src="assets/sandia-reproduction-light.svg">
</picture>

*The MILP comes within 0.57 points of the paper's fuel cut and 2.3 points of its run-time cut. Neither reading of the rule matches the paper exactly. The tier re-evaluation reading matches the run-time cut but cycles the battery 703 times against the paper's 235. The measured load is not public, so this is a reproduction on a calibrated synthetic load.*

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/optimiser-advantage-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="assets/optimiser-advantage-light.svg">
  <img alt="Horizontal bars of the receding-horizon MILP's objective cut against the best hindsight-tuned rule: fuel only -1.1 %, with silent windows 4.0 %, with exposure at λ 1, 3 and 10: 10.3, 17.4 and 25.3 %, with a 4 h reserve 14.0 %, with all of these at λ 3 and 10: 18.6 and 25.5 %. Markov threat: mean 29.2 %, paths from 5.8 to 43.0 %." src="assets/optimiser-advantage-light.svg">
</picture>

*Each rule was tuned over a grid of its own parameters and the best one kept with hindsight, which favours the rules. The receding-horizon MILP learns each window only at its notice time. On fuel alone it is 1.1 % worse than the best rule, which is Sandia's result. Once exposure or the reserve is priced, it is 10 to 26 % better.*

<details>
<summary>What the advantage study does not show</summary>

* The site is synthetic and small (4 days, three 60 kW sets).
* The size of the gain depends on λ and on the exposure parameters, which have no empirical basis.
* The rules were not designed with the exposure index in view. A rule written for it would narrow the gap. The best CALL block moved to 12:00, where the background is loud and PV offsets load, which is a first step in that direction.
* On Markov path 5 the MPC left 50 kWh unserved against the rule's 13 kWh. An 11 h silent period exceeded the 5 h reserve that p = 0.8 buys. A chance constraint at p = 0.8 accepts that outcome by design.

</details>

## Fuel, exposure and reserve

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/pareto-fuel-exposure-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="assets/pareto-fuel-exposure-light.svg">
  <img alt="Scatter of exposure index against fuel. Three MILP series, for reserves of 0, 2 and 4 h, start near an index of 260 to 290 at λ 0 and fall to 155 to 193 at λ 30, while fuel rises only from about 1,082 to 1,110 L. The 8 h reserve series sits near 1,200 L and 260 to 285. Four rule baselines sit between 1,161 and 1,221 L and 291 to 336." src="assets/pareto-fuel-exposure-light.svg">
</picture>

*With no reserve, λ 0.3 cuts the exposure index from 286 to 182 for 7 L more fuel. λ 30 reaches 155 for 26 L more than λ 0. A 4 h reserve raises exposure at λ 3 from 159 to 207, because sets must run to hold energy back, and changes fuel by less than 1 %. An 8 h reserve is more than the 400 kWh battery can hold at night: the dispatcher misses it for 55 to 58 of 96 h.*

Read the reserve-shortfall column of `hushgrid pareto` with the Pareto flag. The flag uses the requested reserve level, so the 8 h, λ 30 point is flagged as non-dominated even though it mostly misses its reserve.

## Scope and ethics

* **Proxy, not detection.** The exposure index is a bookkeeping number that grows when sets run, and grows more when the site has said running is less welcome. It is not a detection model and makes no claim about any sensor, listener or observer.
* **No sensor or targeting modelling.** hushgrid models no detection probability, no observer capability and no targeting. Signature appears only as something the site wants to reduce.
* **No operational data.** Every load, PV trace and exposure parameter is synthetic or illustrative and labelled as such in every report. No classified or operational data is used. Parameters should be swept, not trusted.
* **Civilian use.** With a fuel-only objective the same dispatcher plans diesel-off operation for remote communities. The diesel-off check above uses that setting.

## Prior art

Silent battery-only operation is sold in products today, so it is not new. MPC for military microgrids ([Frontiers 2023](https://doi.org/10.3389/fenrg.2023.1257050)) and RL plus MPC ([arXiv 2409.11267](https://arxiv.org/abs/2409.11267)) are mature, and unit commitment has used emissions as an objective ([arXiv 2012.07118](https://arxiv.org/abs/2012.07118)). The research behind this project found no public paper that puts acoustic or thermal signature, or a time-varying threat level, into the dispatch objective. That search was short, and a deeper IEEE Xplore search could still find something.

hushgrid's narrower claim is the combination: a parameterised exposure index in the objective, a threat state that drives a chance-constrained reserve, a Pareto front over fuel, exposure and reserve, a reproduction of the Sandia baseline, and open code.

## Limits

* The exposure index is illustrative. It is not a detection model. Its parameters have no empirical basis and should be swept.
* Loads are synthetic, not military data. PV is a synthetic clear-sky shape with random daily cloud.
* The fuel curve is the Sandia 60 kW TQG curve. Other sets need their own curves.
* The acoustic term ignores spectra, wind, refraction, barriers and directivity, and sums radii over sets as a proxy.
* The battery is one energy store with a constant efficiency. There is no network model, no voltage or frequency limit and no protection check inside hushgrid.
* The minimum load, the reserve and the terminal battery energy are soft constraints with penalties. Reports count the hours below the reserve; read them with every result.
* The default MIP gap is 0.5 % with 60 s per solve. The achieved gap is reported with every schedule.
* The MILP cycles the battery about twice as often as Sandia's optimiser, because neither has a degradation cost.
* AEPI casualty factors are for FY2007, in Iraq and Afghanistan only.

## Connection to Faultline

Turning sets off is how hushgrid lowers exposure. It also leaves an inverter-only island, where fault current is low and protection is weakest, and the dispatcher does this most when the threat is high. The fix is to let hushgrid choose only modes that Faultline has verified.

The hook is in place. Every interval names its mode. Declared modes (`modes:` in the site file) carry Faultline mode ids, and the set, battery and PV ids are the Faultline source ids. `dispatch(site, horizon, allowed_modes=...)` takes one list of allowed modes, or one list per interval:

```python
ok = faultline.passing_modes(faultline.load_network("site_network.yaml"), include_mismatch=True)
sched = hushgrid.dispatch(site, horizon=48, allowed_modes=ok)
```

hushgrid does not import Faultline. `hushgrid modes site.yaml` prints the modes as Faultline-style `{id, sources}` entries to help build the network file. A silent interval needs a battery-only mode in the allowed list, or the MILP is infeasible and `dispatch` raises `DispatchError`.

## Project family

hushgrid is the second of four related tools. They are private for now.

* [faultline](https://github.com/Guinerve/faultline): checks low-voltage protection coordination in every operating mode of an inverter-dominated microgrid, and lists the modes that pass.
* [boardcheck](https://github.com/Guinerve/boardcheck): makes draft design-verification records for LV switchboards, and turns a DXF single-line diagram into a Faultline network file.
* [protected-dispatch](https://github.com/Guinerve/protected-dispatch): joins boardcheck, Faultline and hushgrid. It tests one claim: a dispatcher that goes silent puts the site into an inverter-only island, its weakest protection state.

## Development

```sh
uv sync
uv run ruff check .
uv run pytest -q
uv run --group figures python scripts/make_figures.py            # redraw every figure in assets/
uv run --group figures python scripts/make_figures.py --rerun    # rerun the validation scripts first
uv run python validation/advantage.py                            # optimiser against rules, 3 to 4 min
uv run python validation/sandia_fob.py                           # Sandia reproduction, about 8 min
```

The figure script runs the dispatcher, the baselines and the Pareto sweep on the example site, and reads the validation results from `validation/results/`. It prints every number it draws. Two runs give identical SVGs.

Documentation: [docs/model.md](docs/model.md) (site file, exposure index, threat and reserve, MILP, modes, baselines, metrics, Python API) and [docs/validation.md](docs/validation.md) (Sandia reproduction, optimiser against rules, diesel-off comparison, tests).

## Licence

MIT. See [LICENSE](LICENSE).
