# 0042. Temporary compatibility for the pinned Benchmark adapter

Brazilian Portuguese: [português brasileiro](0042-benchmark-adapter-compatibility.pt-br.md).

- **Status:** Proposed
- **Date:** 2026-12-08
- **Components:** Core, Benchmark
- **Issues:** [Core #384](https://github.com/A11yDevs/acessilia/issues/384)

## Context

The pinned Benchmark adapter (`810c748`) uses three Core internals. Its
`structure` and `pipeline` modes need those interfaces during migration.

## Proposed decision

Limit the temporary P3 exception to this pin and the adapter's existing use
of the settings-based Toolbox factory, service entry point and canonical
conversion helper. Core callers continue to pass explicit job configuration
through `acessilia_core`.

Core maintainers own the bridge and its two-mode CI smoke test. Benchmark
maintainers migrate `structure` to public SDK clients and `pipeline` to a
public Core entry point. Accepting the exception requires review by both
teams.

## Consequences

When CI passes for both modes using only public interfaces, update the
Benchmark pin and remove the bridge and exception in the same change.
