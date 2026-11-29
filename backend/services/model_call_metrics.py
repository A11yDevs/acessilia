"""Process-local admission signals the service exports (#829).

The model-call runner already exposes occupancy in ``snapshot()``; this module
adds the counters that belong to the Core's policy rather than to the runner:
admission retries, calls recovered by a retry, method steps deferred by local
capacity and objects left degraded by ``admission_rejected``.

It is deliberately not a telemetry subsystem: no network, no thread, no
storage. ``GET /api/v1/metrics`` reads the snapshot and the process exposes the
counters to operators and benchmarks. Counters are monotonic for the life of
the process and reset with it; a multi-replica deployment aggregates them per
instance. Labels stay bounded (agent kind, method, object kind, reason), never
the page, document or image that generated the event.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from threading import RLock
from time import monotonic
from typing import Any, cast

from acessilia_core.logger import logger

#: The bounded categories a payload may report; an unknown key is folded into
#: ``other`` so a malformed/historical payload cannot grow label cardinality.
_DEGRADED_KINDS = frozenset({"pictures", "tables", "formulas"})


@dataclass
class ModelCallMetrics:
    """Thread-safe counters for admission outcomes across one process."""

    _lock: RLock = field(default_factory=RLock, repr=False, compare=False)
    _started_at: float = field(default_factory=monotonic, repr=False, compare=False)
    admission_retries: int = 0
    admission_retry_recovered: int = 0
    retries_by_kind: dict[str, int] = field(default_factory=dict)
    recovered_by_kind: dict[str, int] = field(default_factory=dict)
    deferred_steps: int = 0
    deferred_targets: int = 0
    deferred_by_method: dict[str, int] = field(default_factory=dict)
    deferred_by_kind: dict[str, int] = field(default_factory=dict)
    degraded_targets: int = 0
    degraded_by_kind: dict[str, int] = field(default_factory=dict)
    degraded_by_reason: dict[str, int] = field(default_factory=dict)

    def record_admission_retry(
        self, *, kind: str, recovered: bool = False
    ) -> None:
        """Record one admission retry, or the recovery of a rejected call."""
        with self._lock:
            if recovered:
                self.admission_retry_recovered += 1
                by_kind = self.recovered_by_kind
            else:
                self.admission_retries += 1
                by_kind = self.retries_by_kind
            by_kind[kind] = by_kind.get(kind, 0) + 1

    def record_deferred_step(self, *, method: str, kind: str, targets: int) -> None:
        """Record one method step deferred by a local admission rejection."""
        count = max(0, targets)
        with self._lock:
            self.deferred_steps += 1
            self.deferred_targets += count
            self.deferred_by_method[method] = self.deferred_by_method.get(method, 0) + 1
            self.deferred_by_kind[kind] = self.deferred_by_kind.get(kind, 0) + count

    def record_degraded(self, failures: Mapping[str, Mapping[str, int]] | None) -> None:
        """Count the objects a payload leaves degraded by ``admission_rejected``.

        ``failures`` is the payload's ``pddl_visual_failures`` map
        (``{"pictures": {"admission_rejected": 2}}``). A run that ended with the
        objects still unresolved is the terminal state; transient deferrals are
        counted by :meth:`record_deferred_step` instead.
        """
        if not isinstance(failures, Mapping):
            return
        with self._lock:
            for kind, by_reason in failures.items():
                # Metrics must never fail a job: a malformed or historical
                # payload shape contributes nothing instead of raising.
                if not isinstance(by_reason, Mapping):
                    continue
                count = by_reason.get("admission_rejected", 0)
                if not isinstance(count, int) or isinstance(count, bool) or count <= 0:
                    continue
                label = kind if kind in _DEGRADED_KINDS else "other"
                self.degraded_targets += count
                self.degraded_by_kind[label] = self.degraded_by_kind.get(label, 0) + count
                self.degraded_by_reason["admission_rejected"] = (
                    self.degraded_by_reason.get("admission_rejected", 0) + count
                )

    def snapshot(self) -> dict[str, Any]:
        """A JSON-ready copy, sorted for a stable response and a readable diff."""
        with self._lock:
            return {
                "uptime_seconds": round(monotonic() - self._started_at, 3),
                "admission_retries": self.admission_retries,
                "admission_retry_recovered": self.admission_retry_recovered,
                "retries_by_kind": dict(sorted(self.retries_by_kind.items())),
                "recovered_by_kind": dict(sorted(self.recovered_by_kind.items())),
                "deferred_steps": self.deferred_steps,
                "deferred_targets": self.deferred_targets,
                "deferred_by_method": dict(sorted(self.deferred_by_method.items())),
                "deferred_by_kind": dict(sorted(self.deferred_by_kind.items())),
                "degraded_targets": self.degraded_targets,
                "degraded_by_kind": dict(sorted(self.degraded_by_kind.items())),
                "degraded_by_reason": dict(sorted(self.degraded_by_reason.items())),
            }

    def reset(self) -> None:
        """Reset every counter; tests and a fresh process use it."""
        with self._lock:
            self._started_at = monotonic()
            self.admission_retries = 0
            self.admission_retry_recovered = 0
            self.retries_by_kind.clear()
            self.recovered_by_kind.clear()
            self.deferred_steps = 0
            self.deferred_targets = 0
            self.deferred_by_method.clear()
            self.deferred_by_kind.clear()
            self.degraded_targets = 0
            self.degraded_by_kind.clear()
            self.degraded_by_reason.clear()


#: The process's counters; the API and the run ports share this object.
model_call_metrics = ModelCallMetrics()


def record_payload_metadata(metadata: Any) -> dict[str, Any] | None:
    """Count a live payload's degradation and return its metadata, if any.

    The service's ``process`` uses the return value as the canonical metadata
    it already kept; a non-dict (a cached or legacy result) leaves the counters
    untouched (#829).
    """
    if not isinstance(metadata, dict):
        return None
    try:
        model_call_metrics.record_degraded(metadata.get("pddl_visual_failures"))
    except Exception:  # noqa: BLE001 - metrics are best effort, never a run failure
        logger.opt(exception=True).debug("admission metrics observer failed; ignored")
    return cast(dict[str, Any], metadata)


__all__ = ["ModelCallMetrics", "model_call_metrics", "record_payload_metadata"]
