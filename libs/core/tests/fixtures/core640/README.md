# Core #640 independent fixtures, version 1

[Brazilian Portuguese](README.pt-br.md)

These synthetic fixtures exercise delivered contracts at Core revision
`c56b874119ac7562c7de4039e38c164a9d432fab` (develop after #1087, including
#1086). They are test inputs and expected outcomes, not a new public observation
envelope, persistence protocol or historical production checkpoint.

| Fixture | Production boundary exercised | Independent oracle |
| --- | --- | --- |
| `v1/planning.json` | Static `obligations@2.4`, complete manifest/domain binding, retargeting and execution resume | Frozen manifest hash and plan; same-projection changes rejected before handlers; selected step statuses and exact handler counts |
| `v1/outcomes.json` | Existing typed SDK errors at the executor | Failure retains its cause and failed obligation; zero alternative calls; explicit failed report without automatic replanning |

The planning fixture uses the existing `pddl_support` builders: three paragraph
targets, three selected obligations served by `human-review`, and one dependency
from `o-dependent` to `o-first`. `PlannerAgent.plan` supplies the frozen plan;
only `generated_at` is fixed to the manifest's synthetic timestamp. Tests exclude
that volatile field when comparing regenerated plans. This is a fixture for the static
internal backend, not a universal sequence/cost requirement for all backends.

Successful handlers in continuation tests are deterministic test doubles for
ordinary planned effects. The real `human-review` handler is tested separately
and remains unsuccessful and unvalidated. The checkpoint test serializes an
executor snapshot and uses a fresh executor; it does not demonstrate durable
observation commitment or actual process/storage restart qualification.

Keep v1 inputs and their original contract identities/hashes. Add a new fixture
version for changed contracts. Do not rewrite these into a claimed historical
#908 fixture or invent an adapter for an unsupported checkpoint window.

## Dependencies and limits

- Available: #632's delivered `PlanningEngine` seam and existing bindings;
  #1086 journal/authority/typed-consumer changes; Toolbox #259's merged
  implementation of the operational slice under #255. Journal failure fixtures
  live in [`tests/fixtures/core640`](../../../../../tests/fixtures/core640/README.md).
- Pending: agreed correlated observation/validator fixtures coordinated by #632,
  and #639's applicable stable call/target correlation and delivery integration.
  PL-02 committed replay, consumption collisions, competing deliveries, partial
  logical commitment and atomic/recoverable decision/effect/progress are stopped
  at this dependency boundary. No consumption key or commitment store is defined.
- Content/context changes under unchanged IDs/types are tested **before** plan
  use, through the complete manifest binding. During an existing execution,
  these tests cover the delivered retargeting/applicability checks and expected
  predecessor effects; they do not certify complete context-sensitive invalidation.
- General eligibility, catalogue reacquisition (#940), failure/discovery limits,
  final typed termination and the supported backend/version matrix remain pending.
- Bootstrap, ADR-0036 selective formula invalidation and ADR-0026 export behavior
  remain under their existing tests. No bootstrap capability becomes a fabricated
  planned action, and no satisfied obligation is reopened by this fixture corpus.

The candidate operational contract remains Draft/Proposed and ADR-0040 remains
`observe`; verification/durable enablement is unchanged. This corpus does not
qualify a provider, select the final recognition/no-recognition contract, add an
async dispatcher, introduce UUIDv7/watermarks, or complete G07/G08 or units 3/4.

Run the scoped modules with the existing environment, serially:

```sh
test-heavy python -m pytest -n 0 \
  libs/core/tests/test_core640_plan_validity.py \
  libs/core/tests/test_core640_observation_boundaries.py
```
