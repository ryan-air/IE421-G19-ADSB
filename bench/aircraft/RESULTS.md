# Chicago replay results

See [study design and replication](STUDY.md). One 3,151,103,858-byte Beast capture spans 123 h 26 min 27 s with 171,798,081 records. SHA-256 of raw input is `29f4db52529d2122f002d2c9ec74f7fa0b485caaba180a3289c2fd45695a3649`. Receiver location is provisional. Of 6,726 candidate segments, 6,444 fall within the five complete study days (2,389 addresses). The table uses held-out day five with address exclusion. Timings exclude feature extraction.

Each error cell gives mean / median / 95th percentile in metres across windows. The interval is for the equal-address hybrid minus Kalman mean in metres. Negative favors hybrid. Coverage gives empirical hybrid percentages at nominal 50/80/95 and the gateway cone at 95.

## 30 seconds (2.75 s evaluation)

|Group|Addresses / segments / windows|Kalman|History|Cluster|LSTM|Spatial|Hybrid|NACp hybrid|Difference [95% interval]|Coverage %|
|---|---|---|---|---|---|---|---|---|---|---|
|all|792 / 1295 / 23900|208.58 / 100.18 / 817.71|298.82 / 130.80 / 1176.52|349.42 / 177.09 / 1265.75|319.63 / 188.16 / 1068.10|291.09 / 135.56 / 1205.70|208.58 / 100.18 / 817.71|208.54 / 100.18 / 817.71|0.00 [0.00, 0.00]|48.7 / 79.1 / 94.8 / 96.5|
|ORD-climb|338 / 398 / 11002|182.00 / 105.19 / 651.61|234.51 / 120.07 / 867.74|239.92 / 146.11 / 896.35|231.85 / 140.47 / 779.68|220.64 / 118.18 / 774.04|182.00 / 105.19 / 651.61|181.91 / 105.17 / 651.61|0.00 [0.00, 0.00]|46.4 / 81.1 / 96.6 / 98.2|
|ORD-descent|275 / 321 / 452|70.82 / 44.65 / 166.55|80.75 / 45.49 / 266.50|165.37 / 109.23 / 616.17|159.14 / 139.88 / 368.33|110.61 / 71.22 / 321.08|70.82 / 44.65 / 166.55|70.84 / 44.52 / 166.55|0.00 [0.00, 0.00]|85.8 / 96.2 / 99.6 / 99.8|
|MDW-climb|265 / 287 / 5073|315.21 / 129.43 / 1463.48|508.31 / 234.15 / 2181.43|545.21 / 257.58 / 2418.62|467.12 / 222.31 / 1930.83|462.76 / 219.69 / 1897.97|315.21 / 129.43 / 1463.48|315.21 / 129.43 / 1463.48|0.00 [0.00, 0.00]|41.2 / 67.5 / 89.2 / 91.6|
|MDW-descent|256 / 289 / 7373|183.33 / 82.69 / 739.61|264.01 / 123.80 / 1031.07|389.37 / 254.32 / 1181.80|358.96 / 263.73 / 979.24|289.17 / 138.49 / 1186.67|183.33 / 82.69 / 739.61|183.33 / 82.69 / 739.61|0.00 [0.00, 0.00]|55.0 / 83.0 / 95.7 / 97.0|

## 60 seconds (3.48 s evaluation)

|Group|Addresses / segments / windows|Kalman|History|Cluster|LSTM|Spatial|Hybrid|NACp hybrid|Difference [95% interval]|Coverage %|
|---|---|---|---|---|---|---|---|---|---|---|
|all|675 / 1055 / 22282|681.44 / 339.01 / 2570.01|847.34 / 426.63 / 3152.03|969.44 / 492.48 / 3247.48|984.79 / 611.31 / 2993.50|771.78 / 382.29 / 2957.74|672.49 / 325.17 / 2595.64|671.62 / 323.99 / 2591.32|-7.94 [-11.71, -4.17]|47.0 / 78.7 / 94.8 / 94.1|
|ORD-climb|336 / 394 / 10424|571.17 / 320.34 / 2043.92|668.44 / 367.92 / 2430.20|642.91 / 389.51 / 2221.08|681.45 / 409.64 / 2366.49|586.39 / 320.20 / 2073.74|543.73 / 291.38 / 1982.24|542.32 / 289.78 / 1980.85|-22.27 [-27.37, -16.48]|50.7 / 83.1 / 97.1 / 96.2|
|ORD-descent|80 / 85 / 137|321.04 / 132.83 / 1094.27|381.89 / 176.22 / 1416.45|834.54 / 792.95 / 1883.50|695.86 / 520.37 / 1348.54|456.69 / 281.20 / 1366.48|338.47 / 154.05 / 1116.74|340.27 / 167.63 / 1125.32|16.43 [8.73, 24.31]|66.4 / 90.5 / 99.3 / 99.3|
|MDW-climb|265 / 287 / 4712|1003.23 / 482.51 / 4192.23|1354.21 / 702.77 / 5492.14|1482.08 / 691.77 / 6317.23|1294.75 / 703.87 / 4831.86|1207.93 / 618.41 / 4499.74|1014.95 / 477.64 / 4278.44|1014.31 / 479.16 / 4283.69|9.23 [-5.09, 23.30]|37.5 / 66.3 / 89.0 / 88.4|
|MDW-descent|256 / 289 / 7009|636.15 / 316.19 / 2460.57|781.74 / 414.30 / 2926.12|1113.07 / 808.92 / 3021.35|1233.20 / 965.88 / 2901.16|760.44 / 408.45 / 2826.62|640.28 / 320.29 / 2525.71|640.02 / 320.86 / 2527.58|-1.15 [-5.52, 3.31]|47.6 / 80.1 / 95.1 / 94.5|

## 120 seconds (2.90 s evaluation)

|Group|Addresses / segments / windows|Kalman|History|Cluster|LSTM|Spatial|Hybrid|NACp hybrid|Difference [95% interval]|Coverage %|
|---|---|---|---|---|---|---|---|---|---|---|
|all|646 / 968 / 19868|2321.40 / 1468.63 / 7599.05|2596.92 / 1665.88 / 8371.38|2632.72 / 1470.51 / 8543.72|2910.51 / 2067.12 / 8010.97|2158.06 / 1214.97 / 7500.73|2110.32 / 1187.99 / 7324.34|2108.99 / 1187.25 / 7314.62|-243.09 [-277.89, -208.52]|46.4 / 78.1 / 94.7 / 90.6|
|ORD-climb|335 / 393 / 9423|1903.24 / 1284.89 / 5900.55|2070.08 / 1427.62 / 6445.59|1749.87 / 1129.64 / 5542.23|2025.98 / 1442.73 / 6070.01|1623.88 / 982.28 / 5217.34|1605.89 / 948.95 / 5228.87|1602.89 / 942.81 / 5201.57|-281.63 [-317.58, -239.25]|53.9 / 84.6 / 98.1 / 94.6|
|ORD-descent|3 / 3 / 44|2217.12 / 1701.37 / 4689.14|2410.11 / 1614.13 / 5386.56|3066.78 / 2964.41 / 5631.61|3579.01 / 3613.53 / 7383.48|2347.23 / 1765.33 / 5486.66|2279.94 / 1715.44 / 5174.37|2282.13 / 1715.27 / 5175.34|358.11 [-86.50, 1041.96]|20.5 / 79.5 / 97.7 / 95.5|
|MDW-climb|261 / 283 / 4053|3252.50 / 2008.91 / 11654.40|3833.94 / 2305.56 / 14318.59|3936.66 / 1983.90 / 16085.96|3637.83 / 2191.62 / 12590.80|3324.95 / 1914.90 / 10924.58|3181.49 / 1856.44 / 11051.49|3180.96 / 1856.21 / 11066.31|-400.76 [-573.68, -245.88]|35.0 / 65.3 / 87.3 / 83.1|
|MDW-descent|256 / 289 / 6348|2348.38 / 1515.35 / 7825.64|2590.46 / 1717.05 / 8455.24|3107.69 / 2187.90 / 8627.25|3754.51 / 3287.72 / 8223.11|2204.65 / 1341.28 / 7202.73|2174.00 / 1335.24 / 7376.70|2174.65 / 1336.68 / 7384.54|-230.53 [-266.42, -191.25]|42.7 / 76.7 / 94.4 / 89.6|

The pooled hybrid ties at 30 s and reduces mean error by 1.3% and 9.1% at 60 and 120 s. At 120 s ORD descent has only three segments and regresses. The NACp split saves roughly another 1.3 m overall at 120 s. This does not establish a transferable parked-to-airborne effect. Neither the LSTM nor the cluster fit justifies deployment. Replicate on a new capture before tuning.

## Retrospective endpoint and geometry labels

|Label|Positive / total|Brier model / prevalence|Confidence|Correct / accepted|Correct alerts / alerts|
|---|---|---|---|---|---|
|landing_MDW|289 / 374|0.0169 / 0.1851|0.5|366 / 374|285 / 289|
|landing_MDW|289 / 374|0.0169 / 0.1851|0.7|365 / 369|284 / 288|
|landing_MDW|289 / 374|0.0169 / 0.1851|0.9|361 / 365|280 / 284|
|MDW_ENDEE_geometry|50 / 289|0.1815 / 0.1483|0.5|213 / 289|50 / 126|
|MDW_ENDEE_geometry|50 / 289|0.1815 / 0.1483|0.7|205 / 268|42 / 105|
|MDW_ENDEE_geometry|50 / 289|0.1815 / 0.1483|0.9|167 / 181|6 / 20|

Zero accepted means abstention. ENDEE8 performs worse than prevalence. Endpoint discrimination is much stronger, but the labels come from observed geometry. Across the departure screen, 1,079 of 1,541 observed ORD crossings at 5.5 NM reached 3,000 ft and 1,554 of 1,613 at 8.5 NM reached 4,000 ft. Only 127 of 1,439 MDW candidates showed the screened plateau. Unknown ATC instructions preclude compliance claims.
