"""Lineage, adoption profile and recovery window of a logical commitment (#640).

The policy side of S1 (lineage and access scope), S2 (bounded retention) and
S3 (adoption profile), ratified by the maintainer on 2026-12-14 in #1068. It
imports no storage: the application persists what is declared here (ADR-0016,
ADR-0041).

- A **lineage** is one explicit submission of one document in one access
  scope. Only :class:`NewSubmission` creates it. A resumed or copied job
  inherits the original's (:class:`InheritedLineage`), so a new job UUID is
  not a new right to an effect. A job only points at its lineage.
- The **window** is fixed when the lineage is created. Activity, resumption
  and copies do not extend it. After it, the lineage is ``expired``: neither
  unknown nor absent, and never recreated.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

#: The opt-in adoption/persistence profile of a new job (S3). Identifier and
#: version are separate and immutable. It is not a planning domain, an
#: observation contract or a Toolbox profile; there is no backfill or downgrade.
PILOT_PROFILE = "logical-commitment-pilot"
PILOT_PROFILE_VERSION = 1

NonEmpty = Annotated[str, Field(min_length=1, pattern=r"\S")]
Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
#: Opaque and stable, given by the application. The alphabet refuses e-mail
#: addresses and header values; it cannot prove that a value is not a secret,
#: so the application must never derive it from a token or personal data.
AccessScope = Annotated[str, Field(pattern=r"^[A-Za-z0-9._:-]{1,128}$")]


class CommitmentStoreUnavailable(RuntimeError):
    """The store could not be read or committed: the state is unknown, not absent."""


class CommitmentProfileError(RuntimeError):
    """The job is not enrolled, or the store holds a profile, version or schema
    this reader does not support. Nothing was written."""


class CommitmentOriginError(RuntimeError):
    """The enrollment does not say, or contradicts, where the job comes from."""


class CommitmentExpired(RuntimeError):
    """The lineage's recovery window is over; it is neither extended nor recreated."""


class FrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, allow_inf_nan=False)


class NewSubmission(FrozenModel):
    """A new, explicit submission: the only origin that creates a lineage."""

    document_sha256: Sha256
    access_scope: AccessScope


class InheritedLineage(FrozenModel):
    """A resumption (``source_task_id`` is the job itself) or a copy of a job.

    The digest and scope are checked against the original: another document or
    another access scope does not inherit its decisions.
    """

    source_task_id: NonEmpty
    document_sha256: Sha256
    access_scope: AccessScope


LineageOrigin = NewSubmission | InheritedLineage


@dataclass(frozen=True)
class LineageState:
    """A job's lineage as the store read it, at ``observed_at`` on its clock."""

    lineage_id: str
    access_scope: str
    revision: int
    expires_at: float
    observed_at: float
    retired: bool = False

    @property
    def expired(self) -> bool:
        return self.retired or self.observed_at >= self.expires_at


WindowProblem = Literal["expired", "window_undeclared", "window_exceeded"]


def admission_problem(state: LineageState, work_seconds: float | None) -> WindowProblem | None:
    """Why new work with this declared duration may not start in the window (S2).

    Work is refused early when it does not fit in what is left, instead of
    being promised a recovery that retention cannot guarantee. A replay needs
    no declaration: it starts no work.
    """
    if state.expired:
        return "expired"
    if work_seconds is None or not math.isfinite(work_seconds) or work_seconds < 0:
        return "window_undeclared"
    if state.observed_at + work_seconds > state.expires_at:
        return "window_exceeded"
    return None


__all__ = [
    "PILOT_PROFILE",
    "PILOT_PROFILE_VERSION",
    "AccessScope",
    "CommitmentExpired",
    "CommitmentOriginError",
    "CommitmentProfileError",
    "CommitmentStoreUnavailable",
    "FrozenModel",
    "InheritedLineage",
    "LineageOrigin",
    "LineageState",
    "NewSubmission",
    "NonEmpty",
    "WindowProblem",
    "admission_problem",
]
