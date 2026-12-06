"""Exceptions raised by the Toolbox clients."""

from __future__ import annotations


class ToolboxError(Exception):
    """Erro base para falhas de comunicação com a Acessilia Toolbox."""


class ToolboxProviderUnavailable(ToolboxError):
    """Provedor da Toolbox está offline ou não respondeu."""


class ToolboxTimeout(ToolboxError):
    """A requisição excedeu o timeout configurado."""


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


class ToolboxDatasetNotFound(ToolboxResourceNotFound):
    """The requested Toolbox dataset does not exist (HTTP 404, ``dataset_not_found``)."""


class ToolboxSplitNotFound(ToolboxResourceNotFound):
    """The requested Toolbox dataset split does not exist (HTTP 404, ``split_not_found``)."""


class ToolboxItemNotFound(ToolboxResourceNotFound):
    """The requested Toolbox dataset item does not exist (HTTP 404, ``item_not_found``)."""


class ToolboxOperationNotFound(ToolboxResourceNotFound):
    """The requested Toolbox operation does not exist (HTTP 404, ``operation_not_found``)."""


class ToolboxUploadTooLarge(ToolboxError):
    """The uploaded request exceeds the Toolbox limit (HTTP 413, ``upload_too_large``)."""


class ToolboxIncompatibleEndpoint(ToolboxCapabilityError):
    """A secondary endpoint does not publish the capability as the SDK expects."""


class ToolboxAuthoritySubstituted(ToolboxError):
    """A different operational authority now answers at a previously bound endpoint.

    Refuses implicit continuation or failover across independent authorities
    (ADR candidate for recoverable identified operations, ref c5f75142): an
    identified operation's effective identity must stay the one it was
    admitted under, never silently re-admitted or resumed under a replacement.
    Deliberately not a :class:`ToolboxProviderUnavailable` or
    :class:`ToolboxTimeout` subclass, so callers that fail over on those
    families leave this one alone.
    """


def _describe(exc: ToolboxError) -> str:
    return f"{type(exc).__name__}: {exc}"


__all__ = [
    "ToolboxArtifactNotFound",
    "ToolboxAuthenticationError",
    "ToolboxAuthoritySubstituted",
    "ToolboxCapabilityError",
    "ToolboxCapabilityNotFound",
    "ToolboxContractViolation",
    "ToolboxDatasetNotFound",
    "ToolboxError",
    "ToolboxIncompatibleEndpoint",
    "ToolboxInvalidInput",
    "ToolboxItemNotFound",
    "ToolboxOperationCancelled",
    "ToolboxOperationNotFound",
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
]
