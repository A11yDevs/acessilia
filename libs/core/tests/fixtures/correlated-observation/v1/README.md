# Correlated observation fixtures v1 (#632)

[Brazilian Portuguese](README.pt-br.md)

`observations.json` is a synthetic Core boundary corpus at source revision
`1171b5e35b96b2957f0b000c7475089c9bf6ddf7`, after #1089. Opaque IDs and
fingerprints are explicit fixture inputs, not an ID-generation algorithm.

The envelope's model/schema is Core-owned. Payload identity is the pinned
Toolbox `latex@1` schema and the existing SDK `LatexResult` reader; references
use the existing SDK reference reader. No Toolbox contract file is rewritten.
Absent provenance stays absent. `reference_result` supplies metadata, not
retrieved/verified artifact bytes. All samples are test data, not a captured
provider result or a historical production checkpoint.

Independent oracles distinguish new HTTP attempts/plan replacement from changed
result content, and reject current-context mismatch for a new consumption while
allowing comparison of the original result for historical replay. They do not
implement a decision lookup, consumption key, logical effect or journal.
Non-result outcomes are not compared as result conflicts. The runtime reader
must be used in addition to the envelope JSON Schema.

Keep this fixture identity/version. A changed contract requires a coordinated
new version; the existing `core640/v1` corpus remains unchanged. Real delivery,
retention, providers, storage recovery and PL-02 commitment are outside these
fixtures. No defaults, gates, ADR status, UUIDv7 or watermark is changed.
