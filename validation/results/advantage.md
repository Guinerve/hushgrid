| Objective | Best rule (tuned with hindsight) | Rule J | MPC J | MPC advantage | One-shot J | One-shot advantage | MPC advantage on fuel + lambda x exposure only |
|---|---|---|---|---|---|---|---|
| 1. fuel only (no windows, no reserve) | sandia_dlc[defer, S_L=soc_min, S_P=0.8] | 1,644 | 1,661 | -1.1 % | 1,642 | 0.1 % | -1.2 % |
| 2. fuel + silent windows | sandia_dlc[defer, S_L=soc_min, S_P=0.8] | 1,763 | 1,692 | 4.0 % | 1,653 | 6.2 % | 4.0 % |
| 3. fuel + windows + exposure, lambda 1 | sandia_dlc[substitute, S_L=0.6, S_P=0.9] | 2,070 | 1,858 | 10.3 % | 1,847 | 10.8 % | 10.6 % |
| 3. fuel + windows + exposure, lambda 3 | sandia_dlc[substitute, S_L=0.6, S_P=0.9] | 2,658 | 2,195 | 17.4 % | 2,165 | 18.6 % | 17.9 % |
| 3. fuel + windows + exposure, lambda 10 | call[12:00, 8 h, S_low=default] | 4,465 | 3,336 | 25.3 % | 3,255 | 27.1 % | 24.7 % |
| 4. fuel + windows + 4 h reserve | call[12:00, 8 h, S_low=0.6] | 2,517 | 2,166 | 14.0 % | 2,162 | 14.1 % | 12.0 % |
| 5. fuel + windows + 4 h reserve + exposure, lambda 3 | call[12:00, 8 h, S_low=0.6] | 3,483 | 2,836 | 18.6 % | 2,800 | 19.6 % | 18.7 % |
| 5. fuel + windows + 4 h reserve + exposure, lambda 10 | call[12:00, 8 h, S_low=0.6] | 5,737 | 4,274 | 25.5 % | 4,199 | 26.8 % | 27.4 % |

| Objective | Method | Fuel (L) | Exposure | Run (set-h) | Silent h | Reserve shortfall h | Unserved kWh |
|---|---|---|---|---|---|---|---|
| 1. fuel only (no windows, no reserve) | sandia_dlc[defer, S_L=soc_min, S_P=0.8] | 1,082 | 188.0 | 80 | 21 | 0 | 0.0 |
| 1. fuel only (no windows, no reserve) | mpc (notice-limited) | 1,095 | 181.4 | 70 | 26 | 0 | 0.0 |
| 1. fuel only (no windows, no reserve) | milp (perfect information) | 1,079 | 176.8 | 62 | 34 | 0 | 0.0 |
| 2. fuel + silent windows | sandia_dlc[defer, S_L=soc_min, S_P=0.8] | 1,151 | 323.1 | 81 | 23 | 0 | 0.0 |
| 2. fuel + silent windows | mpc (notice-limited) | 1,105 | 299.5 | 69 | 33 | 0 | 0.0 |
| 2. fuel + silent windows | milp (perfect information) | 1,082 | 286.2 | 62 | 34 | 0 | 0.0 |
| 3. fuel + windows + exposure, lambda 1 | sandia_dlc[substitute, S_L=0.6, S_P=0.9] | 1,161 | 294.2 | 82 | 21 | 0 | 0.0 |
| 3. fuel + windows + exposure, lambda 1 | mpc (notice-limited) | 1,098 | 171.0 | 64 | 34 | 0 | 0.0 |
| 3. fuel + windows + exposure, lambda 1 | milp (perfect information) | 1,095 | 169.5 | 63 | 33 | 0 | 0.0 |
| 3. fuel + windows + exposure, lambda 3 | sandia_dlc[substitute, S_L=0.6, S_P=0.9] | 1,161 | 294.2 | 82 | 21 | 0 | 0.0 |
| 3. fuel + windows + exposure, lambda 3 | mpc (notice-limited) | 1,109 | 163.4 | 66 | 31 | 0 | 0.0 |
| 3. fuel + windows + exposure, lambda 3 | milp (perfect information) | 1,102 | 158.1 | 64 | 32 | 0 | 0.0 |
| 3. fuel + windows + exposure, lambda 10 | call[12:00, 8 h, S_low=default] | 1,199 | 257.0 | 97 | 51 | 0 | 0.0 |
| 3. fuel + windows + exposure, lambda 10 | mpc (notice-limited) | 1,110 | 162.4 | 66 | 35 | 0 | 0.0 |
| 3. fuel + windows + exposure, lambda 10 | milp (perfect information) | 1,104 | 155.7 | 64 | 34 | 0 | 0.0 |
| 4. fuel + windows + 4 h reserve | call[12:00, 8 h, S_low=0.6] | 1,242 | 322.0 | 102 | 46 | 4 | 0.0 |
| 4. fuel + windows + 4 h reserve | mpc (notice-limited) | 1,093 | 258.6 | 64 | 35 | 2 | 0.0 |
| 4. fuel + windows + 4 h reserve | milp (perfect information) | 1,092 | 258.5 | 64 | 34 | 2 | 0.0 |
| 5. fuel + windows + 4 h reserve + exposure, lambda 3 | call[12:00, 8 h, S_low=0.6] | 1,242 | 322.0 | 102 | 46 | 4 | 0.0 |
| 5. fuel + windows + 4 h reserve + exposure, lambda 3 | mpc (notice-limited) | 1,107 | 213.3 | 67 | 33 | 2 | 0.0 |
| 5. fuel + windows + 4 h reserve + exposure, lambda 3 | milp (perfect information) | 1,097 | 206.8 | 64 | 34 | 2 | 0.0 |
| 5. fuel + windows + 4 h reserve + exposure, lambda 10 | call[12:00, 8 h, S_low=0.6] | 1,242 | 322.0 | 102 | 46 | 4 | 0.0 |
| 5. fuel + windows + 4 h reserve + exposure, lambda 10 | mpc (notice-limited) | 1,109 | 202.4 | 67 | 34 | 3 | 0.0 |
| 5. fuel + windows + 4 h reserve + exposure, lambda 10 | milp (perfect information) | 1,099 | 196.5 | 64 | 35 | 3 | 0.0 |

Markov threat (examples/forward_site_markov.yaml, lambda 3, reserve p = 0.8): best rule on the seed average is call[12:00, 8 h, S_low=0.6].

| Seed | Silent h | Rule J | MPC J | MPC advantage | Rule fuel (L) | MPC fuel (L) | Rule exposure | MPC exposure | Rule reserve shortfall h | MPC reserve shortfall h | Rule unserved kWh | MPC unserved kWh |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 5 | 4,359 | 2,549 | 41.5 % | 1,238 | 1,112 | 344.9 | 189.2 | 12 | 3 | 0.0 | 0.0 |
| 2 | 0 | 5,244 | 2,988 | 43.0 % | 1,244 | 1,105 | 473.0 | 338.2 | 14 | 3 | 0.0 | 0.0 |
| 3 | 3 | 4,875 | 3,071 | 37.0 % | 1,240 | 1,104 | 344.6 | 222.5 | 14 | 5 | 0.0 | 0.0 |
| 4 | 11 | 6,749 | 5,488 | 18.7 % | 1,252 | 1,122 | 393.2 | 238.3 | 15 | 7 | 0.0 | 0.0 |
| 5 | 11 | 7,529 | 7,091 | 5.8 % | 1,243 | 1,104 | 419.6 | 256.1 | 15 | 6 | 13.1 | 50.1 |

Mean MPC advantage over the seeds: 29.2 %.
