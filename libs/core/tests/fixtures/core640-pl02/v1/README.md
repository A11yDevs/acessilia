# Private PL-02 fixture corpus v1

[Brazilian Portuguese](README.pt-br.md)

`observations.json` pins the integrated #1091 synthetic result envelope and its
source fixture hash. Original/replay/conflict samples are read with the actual
Core observations API. They are not live provider or historical checkpoint data.

`commitment.json` contains independent semantic oracles, fourteen scenario
requirements and frozen witness examples. The example pool avoids repeating
snapshots; resolving those references only expands input data and executes no
commitment protocol. Scenario aliases, witness labels, decision/progress tokens
and projection field names are private test vocabulary, not production keys,
record formats, APIs or lifecycle states. Protocol/key/store remain UNDECIDED.

The oracle checks supplied snapshots/counters and rejects adversarial examples.
It implements no decision/store/recovery algorithm. Actual adapters must retain
raw independent observations, authorization for each distinct consumption,
semantic counter baselines and real overlap/crash/restart evidence. No production
qualification can be claimed from replaying these synthetic JSON examples.

Keep v1 immutable and version changes explicitly. Current-context validation
for new consumption is separate from replay of a previously committed decision.
No change to #1091/#1089 fixtures, W4 files, journal or default settings.
