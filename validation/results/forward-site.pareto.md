# hushgrid Pareto sweep: forward-site

| reserve | lambda | fuel (L) | exposure | run (set-h) | silent h | reserve shortfall h | unserved kWh | Pareto |
|---|---|---|---|---|---|---|---|---|
| hours 0 | 0 | 1,082 | 286.17 | 62.0 | 34.0 | 0 | 0.0 | yes |
| hours 0 | 0.3 | 1,089 | 181.92 | 62.0 | 34.0 | 0 | 0.0 | yes |
| hours 0 | 1 | 1,095 | 169.53 | 63.0 | 33.0 | 0 | 0.0 | yes |
| hours 0 | 3 | 1,102 | 158.62 | 64.0 | 32.0 | 0 | 0.0 | yes |
| hours 0 | 10 | 1,104 | 156.54 | 64.0 | 34.0 | 0 | 0.0 | yes |
| hours 0 | 30 | 1,108 | 154.53 | 64.0 | 43.0 | 0 | 0.0 | yes |
| hours 2 | 0 | 1,088 | 291.23 | 63.0 | 36.0 | 1 | 0.0 | yes |
| hours 2 | 0.3 | 1,090 | 219.85 | 63.0 | 35.0 | 1 | 0.0 | yes |
| hours 2 | 1 | 1,093 | 201.75 | 63.0 | 35.0 | 1 | 0.0 | yes |
| hours 2 | 3 | 1,098 | 188.72 | 64.0 | 32.0 | 2 | 0.0 | yes |
| hours 2 | 10 | 1,101 | 185.05 | 64.0 | 34.0 | 2 | 0.0 | yes |
| hours 2 | 30 | 1,110 | 168.55 | 65.0 | 42.0 | 7 | 0.0 | yes |
| hours 4 | 0 | 1,092 | 258.49 | 64.0 | 34.0 | 2 | 0.0 | yes |
| hours 4 | 0.3 | 1,094 | 216.43 | 64.0 | 34.0 | 2 | 0.0 | yes |
| hours 4 | 1 | 1,094 | 216.43 | 64.0 | 34.0 | 2 | 0.0 | yes |
| hours 4 | 3 | 1,097 | 206.83 | 64.0 | 34.0 | 2 | 0.0 | yes |
| hours 4 | 10 | 1,102 | 196.50 | 65.0 | 34.0 | 3 | 0.0 | yes |
| hours 4 | 30 | 1,104 | 193.21 | 64.0 | 36.0 | 5 | 0.0 | yes |
| hours 8 | 0 | 1,202 | 284.52 | 92.0 | 20.0 | 55 | 0.0 |  |
| hours 8 | 0.3 | 1,201 | 279.52 | 91.0 | 21.0 | 55 | 0.0 |  |
| hours 8 | 1 | 1,203 | 275.14 | 91.0 | 21.0 | 55 | 0.0 |  |
| hours 8 | 3 | 1,206 | 273.56 | 92.0 | 20.0 | 55 | 0.0 |  |
| hours 8 | 10 | 1,199 | 259.15 | 89.0 | 21.0 | 57 | 0.0 |  |
| hours 8 | 30 | 1,190 | 257.55 | 87.0 | 22.0 | 58 | 0.0 | yes |

Pareto: no other point has less or equal fuel, exposure and unserved energy and a greater or equal reserve level, with one strict. Reserve shortfall hours are intervals where the battery held less than the requirement (penalised, not forbidden).

The exposure index is illustrative and is not a detection model.
