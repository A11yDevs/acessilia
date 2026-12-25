<!-- claude-projects-attribution: {"github_login":"marceloakira"} -->
_Requested by **Marcelo** · [project thread](https://claude.ai/code/project/chan_01Qd5gSCnMbTHqpKqDWmYUY6?thread=cmsg_01Qd5gSCnMbTHqpKqDWmYUY6CDfuNvRMa5ZZwMjtWo75WM)_

**Deploy with no pilot job in progress.** A pilot job started by an older version may have lost the journal rows that this change uses as proof.

## Why

Part of #1068.

When the service stopped in the middle of a pilot job, the recovery kept the formulas already read and then suspended at the first ordinary call. The files were never delivered, and someone had to submit the document again.

## What changes

A recovered pilot job now goes on to the delivery. It makes only the calls it can prove were never sent, and those that may be repeated.

| Call of a recovered pilot job | What it does |
| --- | --- |
| Already sent | Reads the result; never sends it under another identity |
| Never sent, and proven so | Sends it once |
| Without an identity, but published as repeatable | Runs it again |
| Anything else, or no proof | Suspends the job, as before |

- **The proof** comes from the job's record and its journal, read in one transaction. While the pilot's seven days last, no journal row of the job is deleted, so a missing row means a call that was never sent.
- **The permission** is one object that the service puts in the recovery (`backend/services/recovery_permission.py`). Without it, every other job recovers as before.
- **The delivery** keeps its own rule (ADR-0020): it asks again under the same identity, in the pilot too.
- **New requirement:** the pilot needs `TOOLBOX_VERIFY_AUTHORITY=true`. The service does not start with the pilot on and this option off.
- `tests/test_preparation_guard.py` has new cases: before the plan, a recovered pilot job runs only what the closed list allows.

**Limits**

- A call whose result cannot be read suspends the job. The guide lists the cases.
- A pilot job that was still in the queue suspends, like any other job.
- With the option on, a refused Toolbox identity is recorded with the wrong state (#1280). Its fix comes before the final run.
- `TOOLBOX_VERIFY_AUTHORITY` must not be turned off with jobs in progress (#1281). The guide says so.
- Restoring a database backup is not covered. The next PR handles it.

## Verification

**Real run.** An earlier revision ran against a development Toolbox, with page 1 of document 036. I killed the service at 11 different moments, and it recovered the job by itself each time.

- All 11 jobs ended `done`, with two effects each and one submission for each recognition.
- DOCX, HTML, Markdown, TXT and PDF/UA are byte for byte equal to those of the run without a crash.

**What that run does not prove**

- The crops and conversions of that page were already in the Toolbox's cache, so the cache partly explains the equality. The run without cache is left for the final qualification.
- A result still running, a `404`, a `410` and a changed authority were tested only with automated tests.
- The MP3 was not compared: that Toolbox does not have `edge-tts`.

**Automated tests**, on the current `develop`:

- 3737 pass in `libs/core`, 1332 in `libs/sdk` and 5808 in `tests`. The 39 planner tests pass with Fast Downward.
- The 25 cases of `test_compare_pipelines_e2e.py` need the dataset, so they run only in CI ("app tests").
- Ruff and mypy pass.

## Architecture conformance

- [x] **Owner (P1, P2).** The service decides from its own store; the Core and the SDK only ask the permission.
- [x] **Dependencies (P3).** None added.
- [x] **No local executor (P4, P6).** None added.
- [x] **Contracts (P5, P7, P9).** No Toolbox contract change. The SDK gains `grant_recovery`, `recovery_permission` and `may_submit`, in both changelogs.
- [x] **Small and separate (P8).** Only the recovery of a pilot job.
- [x] **Decision recorded.** It follows ADR-0020, ADR-0041 and ADR-0044. The rule is in `docs/f9-automatic-recovery.md`.

## Quality

- [ ] `make test-all`: the docstruct suite was left to CI, because it did not change.
- [x] No new user-facing string.
- [x] The pilot's guide is updated in both languages. `docs/f9-automatic-recovery.md` exists only in English.

---
🤖 Generated with [Claude Code](https://claude.com/claude-code)

https://claude.ai/code/session_01GxVT8sjqffFqYdbuE7xXZr
