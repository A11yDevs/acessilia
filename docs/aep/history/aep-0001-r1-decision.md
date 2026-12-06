# AEP-0001 R1 — explicit maintainer ratification, 2026-12-06

## Decision, authority and source

Canonical document: `A11yDevs/acessilia:docs/aep/AEP-0001-client-sdk.md`; revision **R1**; documentation review **#1099**.

**Outcome: R1 ratified; planning effect conditional on human integration and verified byte equivalence.** The human decision-maker is **Marcelo Akira**, owner of **Architecture & Reliability** under [Core #1077](https://github.com/A11yDevs/acessilia/issues/1077). This log transcribes the explicit maintainer ratification received on 2026-12-06 and the accompanying instruction to record it separately without modifying the AEP. The agent records that supplied decision; it does not infer approval from a login, CI, review recommendation or merge.

The decision covers:

1. Decentralized governance by domain through preparation for 1.0.0: Marcelo Akira for Architecture & Reliability, Jonatha for Applications and Eduardo for Observability & Evaluation. Each decides autonomously within their area; backup contacts are organizational references. Transversal decisions use communication/alignment without collective approval as a gate; maintainers address disagreements directly. Independent technical review, risk-proportionate architectural assessment, technical gates and human merge remain in force.
2. Reservation of AEP-0001/#639, AEP-0002/#735 and AEP-0003/#640 at the canonical addresses in the [Core index](../README.md#initial-pilot-index). Reservation does not accept AEP-0002 or AEP-0003.
3. The **exact AEP-0001 R1 bytes** at Core commit **`0b777abe3a32e2759cffd52f4ffa6d81ae9d41d7`**, SHA-256 **`7ef361fed967c3bf64259e9f1707e8ab84aa820e54b6d3367d4da6e9255747c7`**, with agreement to the other file hashes presented at that same source commit.

This is the separate decision record linked by [PR #1099](https://github.com/A11yDevs/acessilia/pull/1099) and the Core index, as expressly requested by the maintainer. It is not a new approval procedure.

## Exact ratified source package

All source links below identify **`0b777abe3a32e2759cffd52f4ffa6d81ae9d41d7`**, not the later commit that publishes this decision log.

| Source file | SHA-256 agreed by the maintainer |
| --- | --- |
| [AEP-0001 R1](https://github.com/A11yDevs/acessilia/blob/0b777abe3a32e2759cffd52f4ffa6d81ae9d41d7/docs/aep/AEP-0001-client-sdk.md) | `7ef361fed967c3bf64259e9f1707e8ab84aa820e54b6d3367d4da6e9255747c7` |
| [README / global index](https://github.com/A11yDevs/acessilia/blob/0b777abe3a32e2759cffd52f4ffa6d81ae9d41d7/docs/aep/README.md) | `9984ef4b944d347075984b5465a1af803192fafa9a695425ba1477b6c7a33f83` |
| [TEMPLATE](https://github.com/A11yDevs/acessilia/blob/0b777abe3a32e2759cffd52f4ffa6d81ae9d41d7/docs/aep/TEMPLATE.md) | `9fccb18b4d6389fa4cf5db8571d40e8e06060bbae2b343ccb7a06e5a4fb23559` |
| [Traceability](https://github.com/A11yDevs/acessilia/blob/0b777abe3a32e2759cffd52f4ffa6d81ae9d41d7/docs/aep/history/core-639-traceability.md) | `2f557f1364ba418943a7affa8441507081a5184df693836a66ef0ac5655e90b1` |
| [Evidence record](https://github.com/A11yDevs/acessilia/blob/0b777abe3a32e2759cffd52f4ffa6d81ae9d41d7/docs/aep/history/increment-1-r1-proposal.md) | `f7276681b2df0a5f20f5f89a181e978fe0db6211c015c9d5ad2bfd48b6d2f75b` |

The accompanying recording instruction authorizes the separate decision/status updates in this follow-up. Their publication hashes are reported in #1099; they do not replace the source identities above. **The AEP file itself remains byte-identical to the ratified source.** Its pre-ratification wording, including AEP §8, is preserved as part of those exact accepted bytes. The decision log and index supply current decision/effect status externally.

## Scope, conditions and effect

- **Scope and rationale:** accept the reconciled SDK-01–SDK-06 planning baseline and its recorded ownership, compatibility, cancellation and evidence limits. The exact-byte decision resolves ambiguity about which R1 is accepted.
- **RV-01:** **Resolved by explicit human ratification, conditional on human merge and verified equivalence for planning effect.** Ratification is recorded now; neither integration nor equivalence is claimed complete.
- **Baseline effect:** after #1099 is integrated by a human and its AEP bytes match the ratified source, R1 becomes the governing AEP-0001 planning baseline in place of reconciled #639 as the standalone planning reference. #639 retains delivery ownership and its own acceptance. There is no previously accepted AEP-0001 revision to supersede. Until those publication conditions hold, the prior planning reference remains in use.
- **Authorization limits:** this decision authorizes neither implementation, deployment, activation, homologation nor release acceptance. It does not satisfy G07/G08 or any technical gate. Human merge remains a separate action; this worker only prepares #1099 for it.
- **Separate decisions:** R2 remains a later exercise and is not a prerequisite for R1 or release. S1–S5 semantic proposals, PL-02 implementation/commitment and #735 qualification/release acceptance retain their own scope and authority. No provider, retention/restore policy or full F0–F11 result is selected or qualified by this ratification.
- **Continuity:** retain #1099 → #1100 as documentation integration order and preserve independently authorized 0.3.0 work under #735/G01–G10. AEP adoption introduces no release gate or administrative procedure. Reassess governance while preparing 1.0.0.

## Integration and equivalence status

| Item | Recorded status |
| --- | --- |
| Human ratification | Received 2026-12-06 for the exact source above |
| AEP reservation / decision state | Reserved / Accepted, with planning effect pending integration and equivalence |
| Integration commit and permanent integrated AEP link | Pending human merge; not fabricated in this record |
| Integrated AEP SHA-256 | Not measured before integration; required match: `7ef361fed967c3bf64259e9f1707e8ab84aa820e54b6d3367d4da6e9255747c7` |
| Governing baseline activation | Pending human integration and matching-byte verification |

Use the existing PR record for the actual integration commit, immutable integrated file link and measured comparison once available. Recompute the ratified source with `git show '0b777abe3a32e2759cffd52f4ffa6d81ae9d41d7:docs/aep/AEP-0001-client-sdk.md' | shasum -a 256` and compare the same path at the integration commit. Different commit IDs after squash do not matter when the bytes match. An uncovered AEP byte difference requires an explicit human decision; do not silently reinterpret this ratification.
