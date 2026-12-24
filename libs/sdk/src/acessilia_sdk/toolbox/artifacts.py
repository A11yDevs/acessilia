"""Content-addressed artifacts stored in the Toolbox and their verified download.

Capabilities whose output is a file (e.g. ``document.export.pdf_ua``) return an
``artifact_id`` instead of the bytes. The id is the SHA-256 of the content, so a
download can be checked before it reaches the caller.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import tempfile
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from acessilia_sdk.toolbox.errors import (
    ToolboxContractViolation,
    ToolboxProviderUnavailable,
    ToolboxTimeout,
)
from acessilia_sdk.toolbox.reference import ArtifactReference
from acessilia_sdk.toolbox.transport import raise_for_error

#: Same pattern as ``artifact_id`` in the Toolbox artifact schemas.
ARTIFACT_ID_RE = re.compile(r"^(?:sha256:)?(?P<digest>[0-9a-f]{64})$")

#: Largest artifact :func:`read_artifact` holds in memory, in bytes.
READ_ARTIFACT_MAX_BYTES = 64 * 1024 * 1024


@dataclass(frozen=True)
class ArtifactRef:
    """An artifact id with the SHA-256 digest it promises: the id-parsing helper.

    It accepts an id with or without the ``sha256:`` prefix and needs nothing
    but the id, so callers that only hold an id (a capability's
    ``artifact_id``, a stored record) keep working. The published contract,
    ``artifact/reference@1`` (ADR-0015), is :class:`ArtifactReference`,
    generated from the schema; read it with :func:`parse_reference`.
    """

    artifact_id: str
    digest: str

    @classmethod
    def parse(cls, artifact_id: str) -> ArtifactRef:
        match = ARTIFACT_ID_RE.fullmatch(artifact_id or "")
        if match is None:
            raise ToolboxContractViolation(
                f"Malformed Toolbox artifact_id {artifact_id!r}"
            )
        return cls(artifact_id, match["digest"])


def parse_reference(data: object) -> ArtifactReference:
    """Read an ``artifact/reference@1`` document, with the checks the schema cannot make.

    The generated model validates the schema: every required field, the types,
    the canonical ``sha256:`` id and digest. Unknown fields are ignored, so a
    later version that only adds fields (``@2``) is still read. This adds the
    rule Draft-07 cannot state: ``digest`` equals ``artifact_id``. Missing
    fields are never invented; a document that is not a ``reference@1`` raises
    :class:`ToolboxContractViolation`.
    """
    try:
        reference = ArtifactReference.from_dict(data)
    except ValueError as exc:
        raise ToolboxContractViolation(f"Not an artifact/reference@1: {exc}") from exc
    if reference.digest != reference.artifact_id:
        raise ToolboxContractViolation(
            f"artifact/reference@1 digest {reference.digest!r} differs from "
            f"artifact_id {reference.artifact_id!r}"
        )
    return reference


async def download_artifact(
    http: httpx.AsyncClient,
    ref: ArtifactRef,
    destination: Path,
    *,
    magic: bytes | None = None,
    size_bytes: int | None = None,
) -> None:
    """``GET /v1/artifacts/{id}``, verify it and write it atomically to ``destination``.

    The body is streamed to a hidden ``.part`` file next to ``destination``
    and hashed on the way, so large artifacts are not held in memory. It must
    hash to ``ref.digest`` and, when ``magic`` is given, start with it; when
    ``size_bytes`` is given, it must have that length. The file is synced to
    disk before it replaces ``destination``; a failed or rejected download
    leaves no partial file behind. ``http`` must be the client of the
    endpoint that produced the artifact.

    Toolbox failures raise :class:`ToolboxError` subclasses. Local file system
    errors (for instance a missing destination directory) are the caller's
    and propagate as ``OSError``.
    """
    # Concurrent verified downloads use independent files; the last completed
    # atomic replacement wins. A failed download cannot remove another's file.
    partial: Path | None = None
    try:

        @contextlib.contextmanager
        def to_partial() -> Iterator[Callable[[bytes], object]]:
            nonlocal partial
            fd, name = tempfile.mkstemp(
                dir=destination.parent, prefix=f".{destination.name}.", suffix=".part"
            )
            partial = Path(name)
            with os.fdopen(fd, "wb") as file:
                yield file.write
                file.flush()
                os.fsync(file.fileno())

        digest, head = await _stream(http, ref, to_partial, len(magic or b""))
        _verify(ref, digest, head, magic)
        assert partial is not None
        if size_bytes is not None and partial.stat().st_size != size_bytes:
            raise ToolboxContractViolation(
                f"Artifact {ref.artifact_id} has {partial.stat().st_size} bytes, "
                f"not the {size_bytes} the result declares"
            )
        os.replace(partial, destination)
    except BaseException:
        if partial is not None:
            partial.unlink(missing_ok=True)
        raise
    _sync_directory(destination.parent)


async def read_artifact(
    http: httpx.AsyncClient,
    ref: ArtifactRef,
    *,
    magic: bytes | None = None,
    max_bytes: int = READ_ARTIFACT_MAX_BYTES,
) -> bytes:
    """``GET /v1/artifacts/{id}`` into memory, verified like :func:`download_artifact`.

    For small artifacts the caller uses right away, such as a rendered page. A
    body larger than ``max_bytes`` is refused as soon as it passes the limit,
    without being read to the end; large artifacts go to
    :func:`download_artifact` instead.
    """
    content = bytearray()

    def keep(chunk: bytes) -> None:
        content.extend(chunk)
        if len(content) > max_bytes:
            raise ToolboxContractViolation(
                f"Artifact {ref.artifact_id} exceeds {max_bytes} bytes"
            )

    digest, head = await _stream(
        http, ref, lambda: contextlib.nullcontext(keep), len(magic or b"")
    )
    _verify(ref, digest, head, magic)
    return bytes(content)


def _verify(ref: ArtifactRef, digest: str, head: bytes, magic: bytes | None) -> None:
    """The content hashes to ``ref.digest`` and, when ``magic`` is given, starts with it."""
    if digest != ref.digest:
        raise ToolboxContractViolation(
            f"Downloaded content does not match artifact_id {ref.artifact_id}"
        )
    if magic is not None and not head.startswith(magic):
        raise ToolboxContractViolation(
            f"Artifact {ref.artifact_id} does not start with {magic!r}"
        )


async def _stream(
    http: httpx.AsyncClient,
    ref: ArtifactRef,
    open_sink: Callable[[], AbstractContextManager[Callable[[bytes], object]]],
    head_size: int,
) -> tuple[str, bytes]:
    """Stream the artifact into the sink ``open_sink`` gives; return its hex digest
    and first bytes. The sink is opened only once the Toolbox answers with success.
    """
    hasher = hashlib.sha256()
    head = b""
    try:
        async with http.stream("GET", f"/v1/artifacts/{ref.artifact_id}") as response:
            if not response.is_success:
                await response.aread()
                raise_for_error(response, "artifact.retrieve")
            with open_sink() as sink:
                async for chunk in response.aiter_bytes():
                    hasher.update(chunk)
                    if len(head) < head_size:
                        head += chunk[: head_size - len(head)]
                    sink(chunk)
    except httpx.TimeoutException as e:
        raise ToolboxTimeout(
            f"Timed out downloading artifact {ref.artifact_id}: {e}"
        ) from e
    except httpx.RequestError as e:
        raise ToolboxProviderUnavailable(
            f"Toolbox unavailable at {http.base_url}: {e}"
        ) from e
    return hasher.hexdigest(), head


def artifact_endpoint_urls(*clients: Any) -> set[str]:
    """The Toolbox URLs a set of capability clients may address.

    Each client contributes every URL of its ``endpoints`` (it may fail over to
    any of them); a client without endpoints contributes its ``base_url``
    without a trailing slash, and ``None`` or a client with neither
    contributes nothing.
    """
    urls: set[str] = set()
    for client in clients:
        if client is None:
            continue
        endpoints = getattr(client, "endpoints", ())
        client_urls = {endpoint.base_url for endpoint in endpoints}
        base_url = getattr(client, "base_url", None)
        if not client_urls and isinstance(base_url, str):
            client_urls.add(base_url.rstrip("/"))
        urls.update(client_urls)
    return urls


def one_artifact_endpoint(*clients: Any) -> bool:
    """Whether an artifact id can be shared among these clients.

    An id is valid only within the deployment that stored it. Several URLs are
    independent deployments (ADR-0006, ADR-0013), so the source has to go with
    each call instead of an id; one URL may be a balancer over shared storage.
    Choosing between an upload and the file itself stays with the caller.
    """
    return len(artifact_endpoint_urls(*clients)) <= 1


def _sync_directory(directory: Path) -> None:
    """Persist the rename itself; best effort where directories cannot be opened."""
    try:
        fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


__all__ = [
    "ARTIFACT_ID_RE",
    "READ_ARTIFACT_MAX_BYTES",
    "ArtifactRef",
    "ArtifactReference",
    "artifact_endpoint_urls",
    "download_artifact",
    "one_artifact_endpoint",
    "parse_reference",
    "read_artifact",
]
