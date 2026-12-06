# Core #640 journal fixtures, version 1

[Brazilian Portuguese](README.pt-br.md)

`v1/journal.json` records synthetic failure timelines for the existing Core-owned
journal, at the source revisions and candidate contract reference in the file.
It covers SQL read and COMMIT failures before reservation, after reservation,
and after possible admission with a lost response (`unresolved`). Its oracles
require zero dispatch on failure, rollback without changing an existing row,
`unknown` rather than proven absence on failed lookup, and recovery of the same
operation/authority from a fresh registry when a correlation already exists.

`tests/test_core640_journal_fixtures.py` exercises the actual SQLite transactions
and registry. Only the chosen SQL statement fails; the database is temporary and
the pre-existing unrelated row must survive. As in the existing journal unit
tests, `tests/conftest.py` assumes a qualified SQLite build. These are unit logic
checks, not certification of the host's SQLite, power loss, real HTTP or providers.

The `math.recognize@1` label is opaque correlation data, not final capability or
provider approval. Stable per-target/call slots and PL-02 logical consumption
remain pending #632/#639 deliverables. No new journal, public wire contract,
consumption key or commitment protocol is introduced. Verification and durable
defaults remain unchanged; no release gate is declared.

See the [library fixtures and dependencies](../../../libs/core/tests/fixtures/core640/README.md).
Preserve v1 and its source identities; add a version for changed contracts.

```sh
test-heavy python -m pytest -n 0 tests/test_core640_journal_fixtures.py
```
