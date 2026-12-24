"""The identity of the Toolbox calls that deliver a document (ADR-0019, ADR-0020).

Each export, the PDF/UA audit and the audio is one operation of the job's
journal, in a slot derived from what is asked. A resumed job that asks the same
again names the operation it had admitted, so the Toolbox joins or replays it
while it retains it, and one that never left the Core is simply new. The same
journal is what lets a cancel reach a delivery call.

The service opens :func:`delivery_operations` around a job. Outside it (a
script, a benchmark) the calls go without an identity, as they always did.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from contextvars import ContextVar
from typing import Any

from acessilia_core.config import ToolboxConfig
from acessilia_core.context_scope import scoped
from acessilia_core.ports import (
    RemoteOperations,
    operation_fingerprint,
    remote_operation,
)
from acessilia_core.remote_call_correlation import call_target_slot

_OPERATIONS: ContextVar[RemoteOperations | None] = ContextVar(
    "acessilia_delivery_operations", default=None
)


def delivery_operations(operations: RemoteOperations | None) -> AbstractContextManager[None]:
    """Journal every delivery call made inside the block in ``operations``."""
    return scoped(_OPERATIONS, operations)


@contextmanager
def delivery_call(
    client: Any,
    capability: str,
    content: bytes,
    *,
    toolbox: ToolboxConfig,
    options: Mapping[str, Any] | None = None,
) -> Iterator[None]:
    """One call to ``capability`` with ``content``, under its journaled identity.

    ``content``, ``options``, the provider and the cache policy identify the
    call: the Toolbox refuses an operation id that comes back with another
    request, so a different one takes another slot.
    """
    fingerprint = operation_fingerprint(
        capability,
        input_digest=hashlib.sha256(content).hexdigest(),
        options=dict(options or {}),
        provider=getattr(client, "provider", None),
        use_remote_cache=toolbox.use_remote_cache,
    )
    with remote_operation(
        _OPERATIONS.get(),
        call_target_slot(capability, fingerprint),
        authority=getattr(client, "authority_id", None),
        capability=capability,
        request_fingerprint=fingerprint,
        verify_authority=toolbox.verify_authority,
    ):
        yield


__all__ = ["delivery_call", "delivery_operations"]
