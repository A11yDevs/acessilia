"""Exceptions raised by the Toolbox clients."""

from __future__ import annotations

import httpx


class ToolboxError(Exception):
    """Erro base para falhas de comunicação com a Acessilia Toolbox."""

    #: The capability whose call failed, when the caller recorded it.
    capability: str | None = None


class ToolboxProviderUnavailable(ToolboxError):
    """Provedor da Toolbox está offline ou não respondeu.

    ``answered`` is set when the Toolbox answered an operation call with an
    HTTP status, so the request left the client. ``pre_admission`` is set only
    for the Toolbox's explicit pre-admission refusal (#640 PL-04).
    """

    def __init__(
        self, *args: object, answered: bool = False, pre_admission: bool = False
    ) -> None:
        super().__init__(*args)
        self.answered = answered
        self.pre_admission = pre_admission


class ToolboxTimeout(ToolboxError):
    """A request/provider timed out; ``code`` identifies a known HTTP timeout.

    Network timeouts and unrecognized HTTP 504 responses have no code.
    ``answered`` has the same meaning as on :class:`ToolboxProviderUnavailable`.
    """

    def __init__(
        self, *args: object, code: str | None = None, answered: bool = False
    ) -> None:
        super().__init__(*args)
        self.code = code
        self.answered = answered
        self.pre_admission = False


class ToolboxOperationWaitTimeout(ToolboxError):
    """The synchronous wait elapsed while the admitted operation is non-terminal.

    This is not a provider timeout and grants no automatic retry or endpoint
    failover. Recovery must use the same operation and its bound authority.
    """

    code = "operation_wait_timeout"


class ToolboxProviderExecutionFailed(ToolboxError):
    """The provider was reached and failed on this input (HTTP 502, ``provider_execution_failed``).

    It says something about one input, not about the provider's availability
    (#608): it is neither retried nor failed over, and a caller with other
    inputs may go on sending them. No reading was made, so it is not an answer
    such as "nothing recognized" either.
    """


class ToolboxUnsupportedMediaType(ToolboxError):
    """Tipo de mídia não suportado pela capacidade solicitada."""


class ToolboxResourceNotFound(ToolboxError):
    """A requested Toolbox resource was not found (HTTP 404)."""


class ToolboxArtifactNotFound(ToolboxResourceNotFound):
    """Artefato requisitado não foi encontrado na Toolbox."""


class ToolboxContractViolation(ToolboxError):
    """Resposta da Toolbox violou o contrato esperado."""


class ToolboxProviderOutputInvalid(ToolboxContractViolation):
    """The provider's output failed its declared contract, not the request.

    This is neither endpoint unavailability nor permission for automatic retry,
    endpoint failover or direct-input resend. Recovery remains a Core decision.
    """


class ToolboxCapabilityError(ToolboxError):
    """Capacidade inválida ou não disponível na Toolbox."""


class ToolboxInvalidInput(ToolboxCapabilityError):
    """The Toolbox rejected the input itself (HTTP 400, code ``invalid_input``).

    For example LaTeX that ``math.convert`` cannot parse: the request reached a
    working provider, so retrying or failing over will not help.
    """


class ToolboxAuthenticationError(ToolboxError):
    """Autenticação falhou — chave inválida ou ausente."""


class ToolboxUnavailable(ToolboxProviderUnavailable):
    """No Toolbox provider completed the request; ``causes`` holds each failure.

    When at least one cause is not exclusively a timeout or an unavailable
    instance -- for example a :class:`ToolboxContractViolation`, the bare
    :class:`ToolboxError` of an unmapped HTTP 500, or a capability/catalog
    rejection -- the message says that no provider completed the request
    instead of claiming unavailability. This does not assert that the provider
    executed the requested capability; the typed causes keep that distinction.
    Causes that are only a :class:`ToolboxTimeout` or a
    :class:`ToolboxProviderUnavailable` keep the unavailability wording (#700).
    """

    def __init__(self, causes: list[tuple[str, ToolboxError]]) -> None:
        self.causes = causes
        details = "; ".join(f"{url}: {_describe(exc)}" for url, exc in causes)
        has_non_availability_failure = any(
            not isinstance(exc, (ToolboxTimeout, ToolboxProviderUnavailable))
            for _, exc in causes
        )
        prefix = (
            "No Toolbox provider completed the request"
            if has_non_availability_failure
            else "No Toolbox endpoint available"
        )
        super().__init__(f"{prefix} ({details})")

    def __reduce__(self):
        # ``args`` holds the formatted message; rebuild from ``causes`` so the
        # error survives pickling (process pools, multiprocessing queues).
        return (type(self), (self.causes,))


class ToolboxCapabilityNotFound(ToolboxCapabilityError):
    """The Toolbox does not publish the requested capability (HTTP 404, ``capability_not_found``)."""


class ToolboxProviderNotFound(ToolboxCapabilityError):
    """The Toolbox does not know the requested provider (HTTP 404, ``provider_not_found``)."""


class ToolboxProviderNotBound(ToolboxCapabilityError):
    """The provider exists but is not bound to the requested capability (HTTP 409, ``provider_not_bound``)."""


class ToolboxOperationCancelled(ToolboxError):
    """A cancellation won the Toolbox's terminal transition (HTTP 409, ``operation_cancelled``).

    This is an intentional terminal outcome, not provider unavailability or a
    contract violation: it carries no retry, failover or secondary-provider
    permission, and it is deliberately not a :class:`ToolboxProviderUnavailable`,
    :class:`ToolboxTimeout` or :class:`ToolboxContractViolation` subclass so
    callers that fail over on those families leave this one alone (#1003).
    """


class ToolboxOperationFailed(ToolboxError):
    """The operation authority confirmed a terminal failure (#1199 RV-03).

    This is confirmed terminal evidence, not provider unavailability: the
    Core journal finalizes the operation as ``failed`` instead of leaving it
    ``unresolved`` for a recovery that could only re-read a terminal record.
    ``code`` is the authority's own terminal error code, kept for diagnosis;
    the pre-admission admission marker is deliberately absent, so no retry or
    failover is granted.
    """

    def __init__(self, *args: object, code: str | None = None) -> None:
        super().__init__(*args)
        self.code = code


class ToolboxDatasetNotFound(ToolboxResourceNotFound):
    """The requested Toolbox dataset does not exist (HTTP 404, ``dataset_not_found``)."""


class ToolboxSplitNotFound(ToolboxResourceNotFound):
    """The requested Toolbox dataset split does not exist (HTTP 404, ``split_not_found``)."""


class ToolboxItemNotFound(ToolboxResourceNotFound):
    """The requested Toolbox dataset item does not exist (HTTP 404, ``item_not_found``)."""


class ToolboxOperationNotFound(ToolboxResourceNotFound):
    """The requested Toolbox operation does not exist (HTTP 404, ``operation_not_found``)."""


class ToolboxUploadTooLarge(ToolboxError):
    """The request exceeds a limit the Toolbox published for it (HTTP 413).

    Both published 413 codes map here deliberately. ``upload_too_large`` is the
    deployment-wide upload cap, enforced before any capability sees the
    request; ``payload_too_large`` (A11yDevs/acessilia-toolbox#311) is a
    capability's own, tighter input ceiling -- ``pdf.render@3`` rejects an
    effective binary payload above 32 MiB before its cache lookup and provider
    -- which the Toolbox reports apart so a consumer can tell the two apart.
    Both refuse the extent of the request, not its correctness, the provider's
    health or the authority, so they share this one type instead of adding a
    new public error, and the raised message still names which ceiling answered
    ("Upload too large" versus "Payload too large"). Neither is retried or
    failed over, and a caller that recovers by shrinking the request treats
    both the same: the shrink is bounded and ends on the smallest request it
    can build.
    """


class ToolboxIncompatibleEndpoint(ToolboxCapabilityError):
    """A secondary endpoint does not publish the capability as the SDK expects."""


class ToolboxAuthorityMismatch(ToolboxError):
    """The bound authority is absent from the endpoints or refused by the server.

    This is never an availability failure and never authorizes silent failover
    to another independent Toolbox deployment (#639).
    """


class ToolboxAuthoritySubstituted(ToolboxError):
    """A positively disclosed authority differs from the one expected (#1084/#1085 AR-02).

    Raised only when the Toolbox's authenticated contractual surface
    (``X-Acessilia-Authority-Id``, ref c5f75142) actually discloses a
    *different* identity than the one previously bound in the Core journal
    -- a confirmed substitution, never a guess. Deliberately not a
    :class:`ToolboxProviderUnavailable` or :class:`ToolboxTimeout` subclass,
    so callers that fail over on those families leave this one alone: an
    identified operation must never be silently resumed or re-admitted under
    a replacement authority, including one answering at the same URL.
    """


class ToolboxAuthorityUnconfirmed(ToolboxError):
    """The effective operational authority could not be confirmed (#1084/#1085 AR-02).

    Raised when the Toolbox's authenticated contractual surface is
    unreachable, times out, refuses authentication, or simply discloses no
    identity (including UNKNOWN) -- i.e. whenever the
    probe itself is inconclusive. This is deliberately distinct from
    :class:`ToolboxAuthoritySubstituted`: a probe failure is never proof of
    substitution, but it is equally never accepted as a positive identity
    match -- a build/version fingerprint is diagnostic only and is never
    substituted for a verified identity. Fails closed: no silent failover,
    no implicit retry under an unconfirmed identity.
    """


def sent_before_failure(exc: BaseException) -> bool | None:
    """Whether the request may have left the client before ``exc`` (#640 PL-04).

    ``False`` when the failure is provably before admission: a connect timeout
    or connect error, or the Toolbox's explicit pre-admission 503. ``True`` for
    any other transport cause (a read or write timeout, a read or protocol
    error) and for an operation call the Toolbox answered with 502 (other than
    ``provider_execution_failed``), 503 or 504: the operation may have been
    admitted, an uncertain outcome. ``None`` otherwise, including a local
    timeout and every other HTTP answer.
    """
    if not isinstance(exc, (ToolboxTimeout, ToolboxProviderUnavailable)):
        return None
    cause = exc.__cause__
    if isinstance(cause, httpx.TransportError):
        return not isinstance(cause, (httpx.ConnectTimeout, httpx.ConnectError))
    if exc.answered:
        return not exc.pre_admission
    return None


def _describe(exc: ToolboxError) -> str:
    return f"{type(exc).__name__}: {exc}"


__all__ = [
    "ToolboxArtifactNotFound",
    "ToolboxAuthenticationError",
    "ToolboxAuthorityMismatch",
    "ToolboxAuthoritySubstituted",
    "ToolboxAuthorityUnconfirmed",
    "ToolboxCapabilityError",
    "ToolboxCapabilityNotFound",
    "ToolboxContractViolation",
    "ToolboxDatasetNotFound",
    "ToolboxError",
    "ToolboxIncompatibleEndpoint",
    "ToolboxInvalidInput",
    "ToolboxItemNotFound",
    "ToolboxOperationCancelled",
    "ToolboxOperationFailed",
    "ToolboxOperationNotFound",
    "ToolboxOperationWaitTimeout",
    "ToolboxProviderExecutionFailed",
    "ToolboxProviderNotBound",
    "ToolboxProviderNotFound",
    "ToolboxProviderOutputInvalid",
    "ToolboxProviderUnavailable",
    "ToolboxResourceNotFound",
    "ToolboxSplitNotFound",
    "ToolboxTimeout",
    "ToolboxUnavailable",
    "ToolboxUnsupportedMediaType",
    "ToolboxUploadTooLarge",
    "sent_before_failure",
]
