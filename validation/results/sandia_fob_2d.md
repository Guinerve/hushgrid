| Method | Fuel (gal) | Paper fuel (gal) | Run time (TQG-h) | Paper run time | Fuel cut | Paper fuel cut | Run-time cut | Paper run-time cut | Cycles | Paper cycles |
|---|---|---|---|---|---|---|---|---|---|---|
| Force Provider baseline (no storage) | 272 | 300 | 88 | 96 |  |  |  |  | 0 | 0 |
| DLC + 30 kWh, literal reading (battery defers a start) | 270 | 290 | 82 | 79 | 0.69 % | 3.28 % | 6.25 % | 18.21 % | 2 | 3 |
| DLC + 30 kWh, tier re-evaluation reading (battery can replace a set) | 265 | 290 | 72 | 79 | 2.44 % | 3.28 % | 17.61 % | 18.21 % | 7 | 3 |
| ODC + 30 kWh, MILP, affine fuel fit | 262 | 289 | 70 | 74 | 3.52 % | 3.84 % | 21.02 % | 23.28 % | 5 | 3 |

Horizon 48 h at 15 min steps. Synthetic load: mean 65.7 kW, min 32.0 kW, peak 122.7 kW (calibrated base_kw = 40.019, activity_kw = 74.593; fixed hvac_kw_per_degc = 1.0, noise_kw = 4.0). Paper values are scaled by 0.011 when the horizon is shorter than 180 days.
Set-hours below 30 % load: baseline 0, dlc 0, dlc_sub 0, odc_affine 0. Unserved energy (kWh): baseline 0.0, dlc 0.0, dlc_sub 0.0, odc_affine 0.0.
Compute time (s): rules 0, odc_affine 1.
