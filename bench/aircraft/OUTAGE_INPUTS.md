# Guarding the offline turn pilot

Follow OUTAGE.md with fresh output paths. Check decompressed results using
gzip -dc FILE | sha256sum. Both original and guarded Chicago day five had
50905 origins and digest
6597a3f31e08f325b95f6f92a12f1f9abfed5bf2c5271d0c7f0c3820a6a0b53d.
There is no observed gain on these data. The correction addresses constructed
boundary cases. A zero horizontal displacement has undefined course. Count
missing geometric rates as no geometric alert, retaining labeled rows
including false negatives. Direct evidence may still supply a rate. A
missing target course precludes a turn label but retains the origin and
outage distances. Validate all point times before binary searches. Check
sidecar records against evidence.cpp including the raw three-bit range
without interpreting reserved values as valid accuracy levels.

Run node --test bench/aircraft/outage.test.mjs and, from bench/aircraft,
python3 -m unittest test_outage test_paired_turns. Codex assisted with
development and testing. This pilot assumes local Chicago geometry.
