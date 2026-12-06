# hushgrid baseline comparison: forward-site

Horizon 96 h (4 days), step 1 h. 3 generator(s), PV 120 kW, battery 400 kWh / 120 kW.

| Metric | sandia_dlc | sandia_dlc_substitute | force_provider | call_6h | load_following | diesel_24_7_reference | milp |
|---|---|---|---|---|---|---|---|
| Fuel (L, published curve) | 1,167 | 1,161 | 1,084 | 1,221 | 1,195 | 1,652 | 1,097 |
| Convoy equivalents per 30 days | 0.0236 | 0.0235 | 0.0220 | 0.0247 | 0.0242 | 0.0335 | 0.0222 |
| Generator run time (set-hours) | 85.0 | 82.0 | 106.0 | 85.0 | 100.0 | 255.0 | 64.0 |
| Generator starts | 11 | 11 | 7 | 27 | 11 | 9 | 12 |
| Set-hours below the low-load threshold | 0.0 | 0.0 | 16.0 | 0.0 | 0.0 | 213.0 | 0.0 |
| Silent hours (no set running) | 23.0 | 23.0 | 11.0 | 60.0 | 11.0 | 11.0 | 34.0 |
| Hours a set ran in a silent window | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 |
| Exposure index | 335.57 | 322.50 | 317.93 | 291.32 | 308.85 | 696.92 | 206.83 |
|   acoustic part | 170.86 | 160.34 | 171.21 | 144.48 | 160.11 | 444.08 | 93.53 |
|   thermal part | 164.71 | 162.16 | 146.72 | 146.84 | 148.74 | 252.83 | 113.31 |
| Hours below the reserve requirement | 21.0 | 23.0 | 85.0 | 43.0 | 36.0 | 69.0 | 2.0 |
| Battery equivalent cycles | 1.9 | 2.0 | 0.0 | 4.7 | 0.8 | 0.4 | 2.6 |
| PV curtailed (kWh) | 0 | 0 | 2 | 0 | 155 | 2 | 0 |
| PV share of load | 30.4% | 30.4% | 30.4% | 30.4% | 27.4% | 30.4% | 30.4% |
| Unserved energy (kWh) | 0.0 | 0.0 | 452.1 | 0.0 | 114.4 | 283.2 | 0.0 |

Objective at lambda 3 (fuel cost + lambda x exposure + penalties): sandia_dlc 8,892.7, sandia_dlc_substitute 10,929.1, force_provider 118,063.7, call_6h 21,910.2, load_following 16,721.6, diesel_24_7_reference 78,556.2, milp 2,800.2.

`diesel_24_7_reference` is a reference only. It inflates savings and is not a fair baseline.

## Labels

* The exposure index is an illustrative, parameterised proxy (generator run time weighted by threat state, time of day and ambient conditions, with acoustic and thermal sub-terms). It is not a detection model and makes no claim about real sensors.
* Fuel uses the published fuel-curve points by linear interpolation. Convoys use 97,818 US gal per convoy (AEPI 2009).
* AEPI casualty factors are for FY2007 only, for fuel convoys in Iraq (0.026 per convoy) and Afghanistan (0.042 per convoy), with a 16-truck convoy of 97,818 gallons. They describe one year in two theatres. They are not a forecast for any other place or time.
* Convoy source: Eady, Siegel, Bell, Dicke, 'Sustain the Mission Project: Casualty Factors for Fuel and Water Resupply Convoys', AEPI Final Technical Report, 17 Sep 2009. https://web.archive.org/web/2013id_/http://www.aepi.army.mil/docs/whatsnew/SMP_Casualty_Cost_Factors_Final1-09.pdf
* ambient: synthetic dry-season temperature and an illustrative two-level background noise floor
* load: synthetic: base load + daytime activity + temperature-driven cooling; not military data
* pv: synthetic clear-sky PV shape (dry season, 12.5 S) with random daily cloud; not measured
* All sets share the Sandia TQG fuel curve; the MILP uses its least-squares affine fit, reports use the curve.
* Exposure parameters are illustrative and should be swept; they describe no real sensor.
* Reserve: the battery must cover a 4 h silent period starting at any non-silent interval (T = 4 h, p = 1).
