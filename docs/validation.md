# Validation

This page reports three checks, what each one assumed, and where the result differs from the source. The scripts are in `validation/` and write their tables to `validation/results/`. The unit tests in `tests/` cover the building blocks (section 4).

## 1. Sandia FOB reproduction

**Source.** Headley, Schenkman and Rosewater, "Discrete Logic vs Optimized Dispatch for Energy Storage in a Microgrid", SAND2019-13719C ([OSTI 1643251](https://www.osti.gov/servlets/purl/1643251)). The 5-page paper was fetched and read in full for this build.

**What the paper gives.** A 600-person reconnaissance FOB in the Middle East, six 60 kW TQGs, a 180-day deployment from March to August. The TQG fuel curve (Fig. 1): 1.86, 2.66, 3.73 and 4.66 gal/h at 25, 50, 75 and 100 % load. Force Provider tiers: add a TQG above 80 % of running nameplate, drop one below 40 %. The DLC battery logic with an availability dead-band (eq. 4, 5). The ODC: a MILP with perfect foresight, SOS2 piecewise fuel, 40 % to 80 % load per TQG, charge/discharge exclusivity, solved over 48 days at 5-minute steps and scaled to 180 days. The battery: GS Yuasa VRLA, 60 kW, 76.87 % round trip. Table II: baseline 27,018.19 gal and 8,659.12 TQG-h; DLC 26,132.28 gal, 7,082.47 h, 235.35 cycles; ODC 25,978.98 gal, 6,643.50 h, 290.32 cycles. The text says these are with 30 kWh of storage (3 to 4 % fuel saving, Sec. IV-B).

**What it does not give, and what was assumed.**

| Item | Assumption | Why |
|---|---|---|
| Load | Synthetic: `base + activity x raised cosine (06:00 to 22:00) + 1 kW/degC cooling above 22 degC + AR(1) noise (4 kW, 30 min)`. `base_kw = 40.019` and `activity_kw = 74.593` were fitted so the Force Provider baseline matches Table II's fuel and run time. | The BCIL 1-minute data are not public. |
| Battery energy | 30 kWh | Sec. IV-B text; Table I's unit is 66 kWh rated. |
| SOC bounds and dead-band | `S_min = 0.2`, `S_L = 0.2`, `S_P = 0.9` | Not given. |
| DLC reading | Two readings (below) | The text is ambiguous. |
| Step | 15 min for every method | Paper: DLC 1 min, ODC 5 min. |
| ODC horizon | Rolling 30 h window committed 24 h at a time, perfect forecasts, MIP gap 0.3 % (piecewise) or 0.1 % (affine) | One 180-day MILP is too large; the paper also did not solve one. |

Because the load was calibrated to the baseline, the baseline match is not a test. The reductions are.

The calibration showed something about the real load. Sandia's baseline averages 2.004 TQGs running (8,659 h over 4,320 h). A flat load near 72 kW reproduces that but leaves almost no room for a 30 kWh battery to remove a set. A strongly diurnal load (about 40 to 50 kW at night and 115 to 150 kW at the afternoon peak) fits both baseline numbers and gives battery behaviour close to the paper's. This is an inference from two published totals, not knowledge of the BCIL data.

**Results** (`uv run python validation/sandia_fob.py`, 180 days, 15-min steps):

| Method | Fuel cut | Paper | Run-time cut | Paper | Cycles | Paper |
|---|---|---|---|---|---|---|
| DLC, literal reading (battery only defers a start) | 1.13 % | 3.28 % | 6.98 % | 18.21 % | 165 | 235 |
| DLC, tier re-evaluation (battery can replace a set) | 2.24 % | 3.28 % | 18.07 % | 18.21 % | 703 | 235 |
| ODC, MILP, piecewise fuel (as in the paper) | 3.28 % | 3.84 % | 21.01 % | 23.28 % | 521 | 290 |
| ODC, MILP, affine fuel fit | 3.28 % | 3.84 % | 21.90 % | 23.28 % | 587 | 290 |

Absolute values: baseline 27,018 gal and 8,659 h (matched by calibration); ODC piecewise 26,133 gal and 6,840 h (paper 25,979 gal and 6,644 h). No set ran below 30 % load and no load went unserved in any method.

**Reading.**

* The MILP reproduces the paper's ODC within 0.56 points of fuel saving and 2.3 points of run-time saving. That is close for a synthetic load.
* Neither DLC reading matches the paper exactly. The literal reading saves too little fuel and run time. The tier re-evaluation reading matches the run-time saving (18.07 % against 18.21 %) but cycles the battery three times as much and saves 1 point less fuel. The paper's DLC may sit between the two, or may use a dead-band other than the assumed 0.2 to 0.9.
* The gap between ODC and DLC is 1.0 to 2.2 points of fuel here, against 0.56 points in the paper. The paper's conclusion that optimisation adds about 1 % on fuel alone is reproduced in order of magnitude, not exactly.
* The MILP cycles the 30 kWh battery about twice as often as the paper's ODC (521 against 290). The paper's objective has no battery cost; nor does this run. A small degradation cost would cut cycles at little fuel cost, but the paper does not give one.
* The affine fuel fit gives the same fuel saving as the piecewise curve and solves 15 times faster (29 s against 435 s for 180 days). Reported fuel always uses the published curve, so the fit affects only the choice, not the accounting.

## 2. Does optimisation earn its place once exposure and reserve are priced?

The report's argument: Sandia found optimisation beats rules by only about 1 % on fuel, so optimisation earns its place only when the objective has competing terms. This is a hypothesis. `validation/advantage.py` tests it on `examples/forward_site.yaml` (4 days, three 60 kW sets, 120 kW PV, 400 kWh battery, two silent windows and one elevated-threat night, all synthetic).

For each objective setting:

* every rule-based baseline is run over a grid of its own parameters (DLC readings and dead-bands, including a reserve-aware low-SOC threshold; CALL block start, length and low-SOC threshold; load-following), and the best one is kept **with hindsight**, which is generous to the rules;
* the receding-horizon MILP (24 h horizon, 1 h commit) learns of each silent window only at its notice time, the same information the rules use to pre-charge;
* the one-shot MILP with perfect information is the upper bound.

All schedules are scored with the same objective. "Advantage" is `(J_rule - J_opt) / J_rule`.

| Objective | Best rule (with hindsight) | MPC advantage | One-shot advantage | MPC advantage on fuel + lambda x exposure only |
|---|---|---|---|---|
| 1. Fuel only (no windows, no reserve) | DLC literal, S_P 0.8 | -1.1 % | 0.1 % | -1.2 % |
| 2. Fuel + silent windows | DLC literal, S_P 0.8 | 4.0 % | 6.2 % | 4.0 % |
| 3. Fuel + windows + exposure, lambda 1 | DLC substitute, S_L 0.6, S_P 0.9 | 10.3 % | 10.8 % | 10.6 % |
| 3. Fuel + windows + exposure, lambda 3 | DLC substitute, S_L 0.6, S_P 0.9 | 17.4 % | 18.6 % | 17.9 % |
| 3. Fuel + windows + exposure, lambda 10 | CALL 12:00 for 8 h | 25.3 % | 27.1 % | 24.7 % |
| 4. Fuel + windows + 4 h reserve | CALL 12:00 for 8 h, S_low 0.6 | 14.0 % | 14.1 % | 12.0 % |
| 5. Fuel + windows + reserve + exposure, lambda 3 | CALL 12:00 for 8 h, S_low 0.6 | 18.6 % | 19.6 % | 18.7 % |
| 5. Fuel + windows + reserve + exposure, lambda 10 | CALL 12:00 for 8 h, S_low 0.6 | 25.5 % | 26.8 % | 27.4 % |

In physical terms at lambda 3 with the reserve (setting 5): the best rule burns 1,242 L, scores 322 on the exposure index, runs 102 set-hours and is below the reserve for 4 h; the MPC burns 1,107 L, scores 213, runs 67 set-hours and is below the reserve for 2 h. Full tables are in `validation/results/advantage.md`.

**Markov threat.** On `examples/forward_site_markov.yaml` (the same plant, a three-state Markov threat, reserve chance constraint p = 0.8, lambda 3), the best rule on the average of five sampled threat paths is CALL 12:00 for 8 h with a raised low-SOC threshold. Per path the MPC advantage is 41.5, 43.0, 37.0, 18.7 and 5.8 % (mean 29.2 %). The MPC used 10 to 11 % less fuel and scored 28 to 45 % lower on exposure on every path, and it was below the reserve for 3 to 7 h against the rule's 12 to 15 h. On path 5 the MPC left 50 kWh unserved against the rule's 13 kWh: an 11-hour silent period exceeded the 5-hour reserve that p = 0.8 buys, and the rule happened to hold more energy at that moment. A chance constraint at p = 0.8 accepts that outcome by design.

**Finding.** In this example the hypothesis holds. On fuel alone the optimiser and a tuned rule are within about 1 %, which is Sandia's result. The advantage grows to 4 to 6 % with silent windows, to 10 to 27 % as the exposure price rises, and stays at 14 to 27 % with a reserve. Three limits apply. The example is synthetic and small. The size of the advantage depends on lambda and on the illustrative exposure parameters, which have no empirical basis. And the rules were not designed with the exposure index in view; a rule written for it would narrow the gap (the CALL block tuned to 12:00, where the background is loud and PV offsets load, is a first step in that direction).

## 3. Diesel-off behaviour against King Island and NT SETuP (qualitative)

The published summaries (search summaries in the research notes, not full reports): King Island runs diesel-off for more than 20 % of the year, including multi-day periods, with wind, solar and storage ([ARENA](https://arena.gov.au/projects/king-island-renewable-energy-integration-project)). NT SETuP runs solar/diesel hybrid and diesel-off as business as usual and fits "low load capable diesel engines" to raise the solar share ([ARENA SETuP Report 4](https://arena.gov.au/assets/2023/10/NT-SETuP-Performance-Report-4.pdf)).

`validation/diesel_off.py` uses a civilian remote-community-style site: two 320 kW sets (the TQG curve scaled by rating, an assumption), 700 kW of PV at 12.5 S, a synthetic community load, four 14-day blocks across the year, and a fuel-only objective with no threat or exposure.

| Battery (kWh) | Min load | Diesel-off hours | Longest diesel-off run | Solar share | PV curtailed | Fuel (L, 56 days) |
|---|---|---|---|---|---|---|
| 0 | 30% | 0.0% | 0 h | 28.7% | 39.7% | 68,773 |
| 0 | 10% | 0.0% | 0 h | 38.1% | 20.2% | 63,667 |
| 500 | 30% | 61.9% | 14 h | 46.0% | 3.5% | 46,082 |
| 500 | 10% | 62.3% | 14 h | 46.0% | 3.5% | 46,043 |
| 1,500 | 30% | 63.8% | 19 h | 47.7% | 0.0% | 44,630 |
| 1,500 | 10% | 63.5% | 18 h | 47.7% | 0.0% | 44,650 |
| 3,000 | 30% | 63.3% | 20 h | 47.7% | 0.0% | 44,644 |
| 3,000 | 10% | 63.4% | 20 h | 47.7% | 0.0% | 44,634 |

Four 14-day blocks (Jan, Apr, Jul, Oct) at 12.5 S, 1 h steps, 700 kW PV, two 320 kW sets, synthetic community load (mean 202 kW). Receding horizon 48 h, commit 24 h, perfect forecasts, fuel-only objective.

**Comparison.**

* Without a battery, a set must run all the time to form the island, so diesel-off hours are zero. With a 500 kWh battery, 62 % of hours are diesel-off. This matches both King Island and SETuP, which needed grid-forming storage (or equivalent) for diesel-off operation.
* More storage helps only a little here. From 500 kWh to 1,500 kWh, diesel-off hours rise from 62 % to 64 % and curtailment falls from 3.5 % to 0. Beyond that the PV surplus is fully used and the nights need more energy than the surplus provides, so 3,000 kWh gives no further gain. The 0.5-point dip from 1,500 to 3,000 kWh is within the 0.5 % MIP gap and the rolling-horizon effects.
* Without storage, lowering the minimum load from 30 % to 10 % raises the solar share from 28.7 % to 38.1 %, halves PV curtailment (39.7 % to 20.2 %) and cuts fuel by 7.4 %. This is the effect SETuP seeks with low-load-capable engines.
* With storage the minimum load hardly matters, because the sets switch off instead of running light.
* The site cannot show King Island's multi-day diesel-off periods. It has no wind, and PV alone cannot carry the nights, so the longest diesel-off run is 14 to 20 h. Its diesel-off share is higher than King Island's 20 % because its PV is large relative to load (700 kW against a 202 kW mean) and most of its diesel-off hours are daytime hours. These are differences of design, not errors, but they limit the comparison to a qualitative one.

## 4. Pareto sweep on the example site

`hushgrid pareto examples/forward_site.yaml` (table in `validation/results/forward-site.pareto.md`) sweeps lambda over 0, 0.3, 1, 3, 10, 30 and the reserve over 0, 2, 4, 8 h.

* With no reserve, lambda 0.3 cuts the exposure index from 286 to 182 (36 %) for 7 L more fuel (0.6 %). Lambda 30 reaches 155 for 26 L more than lambda 0.
* A 2 h or 4 h reserve raises exposure at a given lambda (for example 159 to 207 at lambda 3 with 4 h), because sets must run to hold energy back. Fuel changes by less than 1 %.
* With a 4 h reserve the battery is below the requirement for 2 to 5 h. Most of these are the first hours, when the starting energy (240 kWh) is below the requirement.
* An 8 h reserve is more than the 400 kWh battery can hold at night. The dispatcher is below it for 55 to 58 of 96 h, burns about 100 L more and scores higher on exposure. The Pareto flag uses the requested reserve level, so the 8 h, lambda 30 point is flagged as non-dominated even though it mostly misses its reserve. Read the shortfall column with the flag.

## 5. Unit tests

`uv run pytest -q` runs 71 tests in about 3 s. They check:

* fuel curve: exact interpolation of the Sandia points, the idle extrapolation, the least-squares affine fit against a hand calculation (0.86 gal/h and 0.0631 gal/kWh), the piecewise segments;
* exposure: the free-field audible radius against its closed form, the level at the computed radius, the ISO 9613-2-style ground term, the exact heat-state decay, the ambient contrast, a set that has just stopped still counting, and the threat and time-of-day scaling;
* threat and reserve: the geometric quantile by hand (11 steps for stay 0.8 and p = 0.9), the fixed-length reserve, padding past the horizon, the Markov sojourn, agreement of the scenario and quantile methods, the conservative load-error bound, window notice, the Markov sub-step root and its refusal for a matrix with no valid root;
* MILP: fuel by hand, low-load operation, exposure moving generation away from a high-threat interval, silent windows, minimum down time, the island rule, the reserve, `allowed_modes` (global and per interval), modes without the battery, declared modes, aggregated against per-set models (equal objectives and per-set minimum up times), and optimality against brute-force enumeration of a 2-set, 3-interval case;
* baselines: Force Provider tiers, DLC Tier 1, deferral and charging, the CALL block, the least-fuel load-following choice, the 24/7 reference, and silent windows for every rule;
* MPC, CLI and the three examples.

## Data labels

* Loads are synthetic. None is military data. NREL End-Use Load Profiles were not used in this build.
* PV is a synthetic clear-sky shape with random daily cloud. It is not measured.
* The exposure index is illustrative. It is not a detection model and makes no claim about real sensors.
* AEPI casualty factors are reported only with their FY2007, Iraq and Afghanistan context.
