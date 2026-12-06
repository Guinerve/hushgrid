| Method | Fuel (gal) | Paper fuel (gal) | Run time (TQG-h) | Paper run time | Fuel cut | Paper fuel cut | Run-time cut | Paper run-time cut | Cycles | Paper cycles |
|---|---|---|---|---|---|---|---|---|---|---|
| Force Provider baseline (no storage) | 27,018 | 27,018 | 8,659 | 8,659 |  |  |  |  | 0 | 0 |
| DLC + 30 kWh, literal reading (battery defers a start) | 26,712 | 26,132 | 8,055 | 7,082 | 1.13 % | 3.28 % | 6.98 % | 18.21 % | 165 | 235 |
| DLC + 30 kWh, tier re-evaluation reading (battery can replace a set) | 26,414 | 26,132 | 7,094 | 7,082 | 2.24 % | 3.28 % | 18.07 % | 18.21 % | 703 | 235 |
| ODC + 30 kWh, MILP, piecewise fuel curve (as in the paper) | 26,133 | 25,979 | 6,840 | 6,644 | 3.28 % | 3.84 % | 21.01 % | 23.28 % | 521 | 290 |
| ODC + 30 kWh, MILP, affine fuel fit | 26,131 | 25,979 | 6,763 | 6,644 | 3.28 % | 3.84 % | 21.90 % | 23.28 % | 587 | 290 |

Horizon 4320 h at 15 min steps. Synthetic load: mean 72.7 kW, min 27.4 kW, peak 148.0 kW (calibrated base_kw = 40.019, activity_kw = 74.593; fixed hvac_kw_per_degc = 1.0, noise_kw = 4.0). Paper values are scaled by 1.000 when the horizon is shorter than 180 days.
Set-hours below 30 % load: baseline 0, dlc 0, dlc_sub 0, odc_affine 0, odc 0. Unserved energy (kWh): baseline 0.0, dlc 0.0, dlc_sub 0.0, odc_affine 0.0, odc 0.0.
Compute time (s): rules 0, odc_affine 29, odc 435.
