# Joint SBS feasibility

Run python3 validation/joint_reports.py FOLDER and python3 -m unittest
discover -s validation. Use complete 1x folders as in ISOLATED_CONTEXT.md.
Use the same horizontal reference for readsb and replay. Preserve distinct
rows. Match accepted fixes (including unchanged positions), by numeric
address and surface/airborne class. Process populated reports first with
the repository spatial tolerance and nonnegative delays through 1 s.
Then allow empty rows with nonnegative delays through 100 ms. Alternating
paths preserve every already-covered report while maximizing cardinality.
Sorting and time indexing limit candidate search. In the worst case
augmentation takes O(VE) time and graph storage O(V+E) per address/type.

|Run|Accepted|Populated matched / available|Blank used / available|Unpaired fixes|
|---|---:|---:|---:|---:|
|November prefix|189352|188785 / 188785|566 / 1749|1|
|December RX1 first 90 s|4697|4609 / 4609|88 / 227|0|
|December RX2 first 90 s|2901|2869 / 2869|32 / 141|0|

All December blanks used were surface reports. No blank validates a
coordinate or establishes transmitter identity. These counts test
feasibility, not agreement. Changed-position unrestricted spatial
maxima remain 4430 of 4505 tracker and 4609 SBS for RX1 and 2830
of 2856 and 2869 for RX2. Both fail 99.9%. View the streams as
correlated. Uncertainty includes wall-clock batching, numeric address
aliasing and the AP selection of the original exports. Codex assisted
with design, implementation and testing.

The sole November unmatched fix is isolated in the joint graph. DF17
TC22, local CPR, no similar populated airborne report anywhere for this
numeric address. The nearest populated and blank reports precede it by
931.989 and 1183.337 seconds respectively. This is consistent with
readsb 3219318 net_io.c modesSendSBSOutput returning for extended
squitter types outside 1–19. No widening of timing tolerances or
reclassification as a successful position match. The exchangeable count
uses all maximum-cardinality assignments, ignoring the secondary
preference for populated reports when computing reachability.

## Second cold start

Repeat the original 1x configuration with --from 0.3 --hours .025
on the Beast import. Window choice preceded the second replay.

|Window|First fit|Spatial maximum|Tracker|SBS|Accepted|Blanks assigned|
|---|---:|---:|---:|---:|---:|---:|
|RX1 start|4429|4430|4505|4609|4697|88|
|RX2 start|2830|2830|2856|2869|2901|32|
|RX1 1080 s|2558|2558|2601|2601|2657|56|
|RX2 1080 s|2233|2233|2243|2233|2247|14|

All four windows admitted joint assignments for every populated report
and every accepted fix. All blank assignments were surface. None
passed the two-sided 99.9% changed-position criterion. These cold
starts sample only three minutes per receiver, with different histories
from a continuous replay. Wall-clock buffering can change the result.
The second window is a temporal check in the same recording.
