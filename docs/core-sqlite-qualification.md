# Core deployment SQLite qualification

Status: Draft/Proposed, ADR-0040 `observe`. Stacked on Core #1086. This
qualifies a candidate deployment image; it does not establish that production
runs it, authorize a rollout, activate authority verification, or declare a gate.

## Pin and provenance

Reuses [Toolbox #258's runbook](https://github.com/A11yDevs/acessilia-toolbox/pull/258)
and its `docs/sqlite-qualification.md` procedure. Core's `infra/Dockerfile`
compiles the official amalgamation and verifies its SHA3-256 before compiling:

- URL: <https://www.sqlite.org/2026/sqlite-amalgamation-3540100.zip>
- Release: SQLite **3.54.1**, above the journal's **3.51.3** floor.
- Archive SHA3-256: `92281c86e2957f9b9305890f9ac04204caa7b677cc868dc326d942689df28e30`.
- Expected `sqlite_source_id()`:
  `2026-10-16 14:45:20 555e07ef33f69a0957d24d8e555b702464a131d6f1607f4c3c1e4551e8e6ca76`.
- Source/checksum independently checked against the official
  [download page](https://www.sqlite.org/download.html) and
  [release record](https://www.sqlite.org/releaselog/3_54_1.html) on 2026-12-06.
- Python build/runtime/source-build base is the existing digest-pinned
  `python:3.12-slim@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b`.

The replacement affects the **whole image**, including all legacy/default-off
traffic; `TOOLBOX_VERIFY_AUTHORITY` does not isolate the library swap. The runtime
installs the compiled library **after** apt upgrades, with Debian's existing `libsqlite3.so.0` SONAME/target. Both system Python and the locked venv
therefore load it through stdlib `sqlite3`; no Python package replacement or
module alias is used. The source stage uses a single gcc invocation, with no
parallel compilation. The version/hash pin is manual. Unsupported architectures
and invalid `SQLITE_PATCH_ENABLED` values fail the build.

`source_id` helps correlate the loaded engine with the official release; it is
not a cryptographic attestation of the running binary by itself. The verified
archive, Dockerfile, base digest, image ID and exact Git commit supply the build
provenance. Record all of them when qualifying a release.

## Startup and journal use

`backend.services.sqlite_runtime.inspect_sqlite_runtime()` opens only `:memory:`
and reads the actual module version, `SELECT sqlite_version()` and
`SELECT sqlite_source_id()`. `check_sqlite_version()` requires the conservative
minimum of the module and live-engine versions to meet the floor. Inspection
failure refuses use; no vendor-backport exception or Python `assert` can bypass
the runtime check, including under `python -O`.

`setup_process()` enforces the guard before normal process configuration,
recovery and job admission, then logs PID, module version, engine version and
source ID and binary SHA-256. The image configures a mandatory
`ACESSILIA_SQLITE_BUILD_MANIFEST` pointing at the source stage's build manifest.
Startup requires exact equality of module version, SQL version and source ID
with that manifest, discovers the library actually mapped via `/proc/self/maps`,
and compares its SHA-256 with the **compiled artifact's** recorded SHA-256.
Missing/unreadable metadata, an ambiguous mapping or any mismatch refuses
startup with `SqliteBuildMismatchError`, including under `python -O`. Developer
hosts without that deployment variable retain the upstream floor check.
The shared deployment runner/console command, API and Telegram startup
already call it; the directly launched web lifespan now calls it too. In the
normal multi-interface runner, API/web/queue work share that runner's process;
there is no separate SQLite worker executable. Direct API and web launches are
also checked in their own processes. The Telegram transport itself is not
started by qualification (no token or external service traffic).

The journal also checks every write **before opening/creating its database**,
independently of `verify_authority`, so library users that bypass normal startup
still refuse unsafe writes. Read-only inspection remains available below the
floor. Observability includes the live source ID. The version check does not
change operation/profile binding or permit rebinding an old row.

The journal remains `history.db`, normally `/app/var/data/history.db`. Existing
production Compose mounts `./var` at `/app/var`; preserve this mount across
container replacement. An operator overriding `DATA_DIR` must keep it on durable
storage too. Runtime data is not persisted by the image filesystem alone.

## Reproduce the real image qualification

The task explicitly authorizes image builds/integration qualification. Use the
machine-wide `test-heavy` lock; run these operations sequentially. Do not use an
unqualified image for deployment. `SQLITE_PATCH_ENABLED=0` exists solely to produce
a real below-floor control from the **same** Dockerfile.

```sh
CORE_QUAL_HEAD=$(git rev-parse HEAD)
test-heavy docker build -f infra/Dockerfile \
  --build-arg GIT_COMMIT="$CORE_QUAL_HEAD" \
  -t acessilia-core:sqlite-qualified .
test-heavy docker build -f infra/Dockerfile \
  --build-arg GIT_COMMIT="$CORE_QUAL_HEAD" \
  --build-arg SQLITE_PATCH_ENABLED=0 \
  -t acessilia-core:sqlite-unqualified .
test-heavy python3 scripts/qualify_core_sqlite.py \
  --expected-commit "$CORE_QUAL_HEAD"
```

The standard-library-only script requires no test packages in the deployment
image and runs six real-image tests, sequentially. It prints both image IDs,
architecture and effective engine evidence, and verifies:

1. System Python and venv Python load SQLite 3.54.1 with the exact official source
   ID; `/proc/self/maps` identifies the loaded shared library. The negative image
   loads actual Debian 3.46.1, with its different vendor source ID.
2. The below-floor image refuses both verification profiles before a journal file
   exists, even with Python optimization enabled.
3. The actual default runner, installed console command, directly launched API
   and directly launched web process fail startup with
   `SqliteVersionUnsupportedError`, before application startup completes.
4. The qualified runner/API/web serve real HTTP health/page requests with
   `TOOLBOX_VERIFY_AUTHORITY=false`; their own startup logs record effective
   module/engine/source evidence with PID. These are process logs, not an
   inference from a new `docker exec` probe alone.
5. A five-column legacy journal is migrated additively; both legacy and verified
   reservations/submission intents commit under live `WAL`, `synchronous=2`
   (`FULL`), `busy_timeout=5000`, `foreign_keys=1`,
   `journal_size_limit=67108864`, `mmap_size=0`. A writer exits via `os._exit(137)`
   while a connection keeps the WAL alive; a fresh container on the same named
   volume recovers the original operation IDs, authority, submitted state and
   verification profiles, preserves the old row, and passes `integrity_check`.
6. A genuine qualified engine with a deliberately mismatched source ID or binary
   SHA-256 in its deployment manifest refuses startup, including under `python
   -O`. These are real configuration/filesystem controls, with no patched Python
   version signals.

No test in this script imports pytest fixtures or patches module/version
signals. Existing host unit tests explicitly assume a qualified engine when the
developer's real SQLite is below the floor; those tests check application logic
and are **not** engine qualification evidence.

## Published-image audit (2026-12-06)

The following are distinct GHCR manifest digests for
`ghcr.io/a11ydevs/acessilia`, not Git commits or the local image IDs used by the
six-test qualification above. `develop` is mutable; its value here is a dated
observation, not a permanent reference.

| Published digest | Source and observed evidence | Runtime/storage limits |
| --- | --- | --- |
| `sha256:3e3d96308471aa5f4a693cfb3b3f43f548753ef0c0314a0603c9a491a510ea6d` | Intermediate post-#1086 commit `4110b253dad2f0cf0ce72b92c77b0aec7a3846e5`, before #1087's SQLite pin/startup verification. [CI/delivery](https://github.com/A11yDevs/acessilia/actions/runs/47688204567/job/146205373140) published `:develop` and `:sha-4110b25`; this is not a qualified SQLite image. | The [#1087 audit](https://github.com/A11yDevs/acessilia/pull/1087) records an authenticated pull returning HTTP 403. The exact published artifact's loaded SQLite version/source ID/library SHA-256 and target storage were not measured. The separate Debian control's 3.46.1 measurement must not be attributed to this digest. |
| `sha256:b79e0d7a6692195441cc3e85e5ca52c8565dee4f35cdb8b9595b0b6dcc1581cd` | #1087 merge `c56b874119ac7562c7de4039e38c164a9d432fab`. [CI](https://github.com/A11yDevs/acessilia/actions/runs/47689482204) passed; its [delivery job](https://github.com/A11yDevs/acessilia/actions/runs/47689482204/job/146209601675) passed API health on the local delivery build and published `:develop` and `:sha-c56b874`. | The post-merge audit reported a pull returning HTTP 403 for this digest as well; this is a separate record from the intermediate image's 403. No independent probe of this published artifact's loaded SQLite version/source ID/library SHA-256 or target storage was obtained. CI smoke success does not transfer the local six-test qualification to this published digest. |
| `sha256:37738d731bbabc7532aca985c426a619220b3484b20a1e44496337a73d9856e5` | Post-#1092 commit `c763d4c99e7f29c65c67b497956d5bde3ec858cf`, the observed `develop` head. [CI](https://github.com/A11yDevs/acessilia/actions/runs/47696733587) passed; its [delivery job](https://github.com/A11yDevs/acessilia/actions/runs/47696733587/job/146232501714) passed API health on the local delivery build and published `:develop` and `:sha-c763d4c`. | Publication and CI were observed; this documentation correction performed no pull or runtime/storage qualification of this digest. No loaded SQLite version/source ID/library SHA-256 or target-storage measurement is recorded here. The earlier digests' HTTP 403 results must not be assigned to this digest. |

The 403 records are access/measurement limitations, not evidence of an unsafe
SQLite version. The measured local qualified image remains
`sha256:bb9f2bfe9ef43036cd7232877ceac28df3ad2f79f384cb805a4279da27a6986f`
from commit `3c232fd8901b09754a1c80fdeff62d86cd5bf31e`; it is not any of the
published manifest digests above. Publication and CI success do not prove
production deployment or qualify the production volume, host reboot or power
loss. This audit adds no qualification, gate or rollout authorization and
preserves SQLite-first, ADR-0040 `observe`, default-off Core authority
verification and the Toolbox durable-admission opt-out.

## Limits

- Executed image qualification covers `linux/amd64` on this Docker host only.
  The Dockerfile supports arm64, but that platform remains unqualified here.
- Container replacement and process crash recovery do not qualify host reboot,
  power loss, filesystem/controller durability or the target production volume.
- No provider execution, authenticated Toolbox identity/cancellation integration,
  full F0–F11 matrix, performance qualification or full local suite is implied.
- Default authority verification remains off. Legacy traffic still requires a
  qualified SQLite engine because it writes the same durable journal. An old
  developer/system SQLite now also refuses normal startup by design.
- Existing CI is left intact. No merge, deployment, release, gate declaration or
  ADR-0040 `enforce` activation is part of this change.
