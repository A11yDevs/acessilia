"""Command line for the SDK: reach the Toolbox without the core (#402).

    python -m acessilia_sdk --endpoint URL [--endpoint URL ...] \\
        [--api-key-file PATH|-] [--timeout SECONDS] COMMAND ...

    catalog                      the first endpoint's catalogue, as JSON
    run CAPABILITY (--file PATH | --artifact ID) [--provider ...] [--parameters JSON]
                                 call an ``execute`` capability; prints its envelope
    upload FILE                  store a file; prints its artifact id
    download ID OUTPUT           a stored artifact, checked against its digest
    formula (--file PATH | --artifact ID) --page N --box L,T,R,B [--origin ...]
                                 the formula chain: crop, recognize, convert,
                                 verbalize; prints every step as JSON
    judge (--file PATH | --artifact ID) --page N
          (--candidate-a TEXT | --candidate-a-file PATH)
          (--candidate-b TEXT | --candidate-b-file PATH)
                                 the page judge: render a page and ask which
                                 transcription it holds; prints every step as JSON
    dataset list | describe | splits | items | item | artifact | sample | sync
                                 the dataset routes; JSON, or the artifact's bytes

Every value comes from the arguments: the SDK reads no settings and no
environment (ADR-0002). The API key is read from a file (``-`` for standard
input) so it never appears in the process list. ``catalog`` reads the first
endpoint, the one every capability call goes to first. The other commands try
the endpoints in order, like the capability clients (ADR-0006, ADR-0014), and
report each endpoint they leave on standard error, so a failover is never
silent even when the call succeeds.

``run`` dispatches by transport. Capabilities in the SDK's registry with the
``execute`` transport go through ``POST /v1/capabilities/{id}:execute``, with
the registry's provider unless ``--provider`` says otherwise. ``rest``
capabilities have routes and arguments of their own, so each has a command
(``REST_COMMANDS``): ``artifact.store`` and ``artifact.retrieve`` are
``upload`` and ``download``, and ``dataset.*`` are the ``dataset``
subcommands, through the SDK's ``ToolboxDatasetClient``. ``run`` points to
them. A capability outside the registry is refused before any request.

``formula`` runs the composition of ``acessilia_sdk.operations.formula``
(``formula_chain``, deprecated as a function) on one box
of a page (ADR-0017): the proof that the chain needs neither the core nor its
settings. Providers are the registry's unless ``--recognize-provider`` or
``--transform-provider`` say otherwise; ``--crop-output`` keeps the crop.

``judge`` runs the composition of ``acessilia_sdk.operations.page_judge``
(``page_judgement``, deprecated as a function) on one
page with two candidate transcriptions (ADR-0017): it renders the page and asks
``document.adjudicate.page`` for ``pB`` (without deciding what ``pB`` means).
Providers are the registry's unless ``--provider`` or ``--render-provider`` say
otherwise; ``--page-output`` keeps the rendered PNG.

``formula`` and ``judge`` are deprecated and leave in the next SDK major
(``DEPRECATED_COMMANDS``). Each still runs its composition here and prints one
line on standard error, before anything else and also when its arguments are
invalid, naming the capabilities to call with the SDK's Python clients instead;
standard output and the exit status are what they were.

Exit status: 0 on success, 1 when the Toolbox or the file system fails
(the typed error is printed on standard error), 2 for invalid arguments.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, NoReturn, TextIO

from acessilia_sdk.operations.formula import (
    FORMULA_CROP_DPI,
    FormulaChain,
    _formula_chain,
)
from acessilia_sdk.operations.page_judge import (
    JUDGE_PAGE_DPI,
    JUDGE_PAGE_MAX_SIDE,
    PageJudgementChain,
    _page_judgement,
)
from acessilia_sdk.toolbox.artifacts import ARTIFACT_ID_RE
from acessilia_sdk.toolbox.capabilities import (
    PROVIDER_DEFAULTS,
    TOOLBOX_CAPABILITIES,
    ToolboxCapability,
)
from acessilia_sdk.toolbox.catalog import CatalogSnapshot, read_catalog, t_client as t
from acessilia_sdk.toolbox.client import ToolboxCapabilityClient
from acessilia_sdk.toolbox.clients.adjudicate import ToolboxAdjudicateClient
from acessilia_sdk.toolbox.clients.artifact import ToolboxArtifactClient
from acessilia_sdk.toolbox.clients.dataset import MAX_PAGE_SIZE, ToolboxDatasetClient
from acessilia_sdk.toolbox.clients.math import ToolboxMathClient
from acessilia_sdk.toolbox.clients.pdf import ToolboxPdfClient
from acessilia_sdk.toolbox.endpoints import ToolboxEndpoint, parse_endpoints
from acessilia_sdk.toolbox.errors import ToolboxError

#: Per-request budget of ``catalog`` without ``--timeout``, as the core's
#: availability gate. The other commands use the clients' own default, since
#: a capability such as an extraction can take minutes.
CATALOG_TIMEOUT_SECONDS = 10.0

#: The command that reaches each ``rest`` capability of the registry.
REST_COMMANDS = {
    "artifact.store": "upload",
    "artifact.retrieve": "download",
    "dataset.list": "dataset list",
    "dataset.describe": "dataset describe",
    "dataset.list_splits": "dataset splits",
    "dataset.list_items": "dataset items",
    "dataset.get_item": "dataset item",
    "dataset.get_artifact": "dataset artifact",
    "dataset.sample": "dataset sample",
    "dataset.sync": "dataset sync",
}

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2


class _CommandParser(argparse.ArgumentParser):
    """A command's parser; a deprecated command's prints ``notice`` when used.

    The notice comes before the errors argparse reports, which end the process
    without returning any arguments. ``--help`` shows it in the description.
    """

    notice = ""
    notice_stream: TextIO | None = None

    def _warn(self) -> None:
        if self.notice:
            print(self.notice, file=self.notice_stream or sys.stderr)

    def parse_known_args(self, args=None, namespace=None):
        parsed = super().parse_known_args(args, namespace)
        self._warn()
        return parsed

    def error(self, message: str) -> NoReturn:
        self._warn()
        super().error(message)


def _parser(stderr: TextIO) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m acessilia_sdk",
        description="Reach the Acessilia Toolbox through its published HTTP contract.",
    )
    parser.add_argument(
        "--endpoint",
        action="append",
        required=True,
        metavar="URL",
        help="Toolbox base URL; repeat for independent deployments, tried in order",
    )
    parser.add_argument(
        "--api-key-file",
        metavar="PATH",
        help="file holding the API key ('-' reads standard input); none sends no key",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        metavar="SECONDS",
        help=(
            f"per-request timeout (catalog: {CATALOG_TIMEOUT_SECONDS:g} s; "
            "other commands: the SDK clients' default)"
        ),
    )
    commands = parser.add_subparsers(
        dest="command", required=True, parser_class=_CommandParser
    )
    commands.add_parser("catalog", help="print the first endpoint's catalogue as JSON")

    run = commands.add_parser(
        "run", help="call an execute capability of the SDK's registry; prints its envelope"
    )
    run.add_argument("capability", help="capability id, e.g. media.inspect")
    source = run.add_mutually_exclusive_group(required=True)
    source.add_argument("--file", type=Path, metavar="PATH", help="input file to upload")
    source.add_argument(
        "--artifact", metavar="ID", help="input already stored in the Toolbox (see 'upload')"
    )
    run.add_argument("--provider", help="provider id (default: the registry's)")
    run.add_argument("--language", help="input language, e.g. pt-BR")
    run.add_argument(
        "--parameters", metavar="JSON", help="capability parameters, as a JSON object"
    )
    run.add_argument(
        "--no-cache", action="store_true", help="do not reuse a cached Toolbox result"
    )

    upload = commands.add_parser("upload", help="store a file; prints its artifact id")
    upload.add_argument("file", type=Path)

    download = commands.add_parser(
        "download", help="download a stored artifact, checked against its digest"
    )
    download.add_argument("artifact_id", help="sha256:<64 hex> or <64 hex>")
    download.add_argument("output", type=Path, help="file to write; its directory must exist")
    _dataset_parser(commands)
    _formula_parser(commands, stderr)
    _judge_parser(commands, stderr)
    return parser


#: The deprecated commands, each with the capabilities to call instead. ``run``
#: does not replace them: it calls the registry's version of a capability, and
#: ``formula`` needs another one of ``pdf.render`` and ``math.recognize``.
DEPRECATED_COMMANDS: dict[str, tuple[str, ...]] = {
    "formula": ("pdf.render@3", "math.recognize@2", "math.convert", "math.verbalize"),
    "judge": ("pdf.render@2", "document.adjudicate.page"),
}


def _deprecation_notice(command: str) -> str:
    return t(
        "warning: the '{command}' command is deprecated and will be removed in the next "
        "major version of the SDK; call these capabilities with the SDK's Python "
        "clients instead (see 'Deprecated commands' in its README): {capabilities}"
    ).format(command=command, capabilities=", ".join(DEPRECATED_COMMANDS[command]))


def _deprecated_parser(commands, command: str, stderr: TextIO, *, summary: str) -> _CommandParser:
    notice = _deprecation_notice(command)
    parser = commands.add_parser(command, help=summary, description=notice)
    parser.notice, parser.notice_stream = notice, stderr
    return parser


def _formula_parser(commands, stderr: TextIO) -> None:
    formula = _deprecated_parser(
        commands,
        "formula",
        stderr,
        summary=t(
            "(deprecated) crop a formula's box, recognize it, convert and verbalize it; "
            "prints each step"
        ),
    )
    source = formula.add_mutually_exclusive_group(required=True)
    source.add_argument("--file", type=Path, metavar="PATH", help="PDF, PNG or JPEG to upload")
    source.add_argument(
        "--artifact", metavar="ID", help="source already stored in the Toolbox (see 'upload')"
    )
    formula.add_argument("--page", type=int, required=True, metavar="N", help="1-based page")
    formula.add_argument(
        "--box", required=True, metavar="L,T,R,B", help="the formula's box, in page units"
    )
    formula.add_argument(
        "--origin",
        choices=("TOPLEFT", "BOTTOMLEFT"),
        help="origin of --box (default: inferred from its edges)",
    )
    formula.add_argument(
        "--candidate", type=int, default=1, metavar="N", help="candidate to speak (1-based)"
    )
    formula.add_argument("--language", default="pt-BR", help="speech language")
    formula.add_argument("--dpi", type=int, default=FORMULA_CROP_DPI, help="crop resolution")
    formula.add_argument("--recognize-provider", help="math.recognize provider")
    formula.add_argument("--transform-provider", help="math.convert and math.verbalize provider")
    formula.add_argument("--crop-output", type=Path, metavar="PATH", help="also write the crop")
    formula.add_argument(
        "--no-cache", action="store_true", help="do not reuse cached Toolbox results"
    )


def _judge_parser(commands, stderr: TextIO) -> None:
    judge = _deprecated_parser(
        commands,
        "judge",
        stderr,
        summary=t(
            "(deprecated) render a page and ask which of two transcriptions it holds; "
            "prints each step"
        ),
    )
    source = judge.add_mutually_exclusive_group(required=True)
    source.add_argument("--file", type=Path, metavar="PATH", help="PDF, PNG or JPEG to upload")
    source.add_argument(
        "--artifact", metavar="ID", help="source already stored in the Toolbox (see 'upload')"
    )
    judge.add_argument("--page", type=int, required=True, metavar="N", help="1-based page")
    cand_a = judge.add_mutually_exclusive_group(required=True)
    cand_a.add_argument("--candidate-a", metavar="TEXT", help="transcription A, as text")
    cand_a.add_argument(
        "--candidate-a-file", type=Path, metavar="PATH", help="UTF-8 file holding transcription A"
    )
    cand_b = judge.add_mutually_exclusive_group(required=True)
    cand_b.add_argument("--candidate-b", metavar="TEXT", help="transcription B, as text")
    cand_b.add_argument(
        "--candidate-b-file", type=Path, metavar="PATH", help="UTF-8 file holding transcription B"
    )
    judge.add_argument(
        "--prompt",
        default="base",
        help="prompt variant, e.g. base, para or err (default: base)",
    )
    judge.add_argument("--dpi", type=int, default=JUDGE_PAGE_DPI, help="page render resolution")
    judge.add_argument(
        "--max-side",
        type=int,
        default=JUDGE_PAGE_MAX_SIDE,
        help="longest side of the rendered page in pixels",
    )
    judge.add_argument("--provider", help="document.adjudicate.page provider")
    judge.add_argument("--render-provider", help="pdf.render provider")
    judge.add_argument(
        "--page-output", type=Path, metavar="PATH", help="also write the rendered page PNG"
    )
    judge.add_argument(
        "--no-cache", action="store_true", help="do not reuse cached Toolbox results"
    )


def _count(minimum: int):
    def parse(text: str) -> int:
        value = int(text)
        if value < minimum:
            raise argparse.ArgumentTypeError(f"must be at least {minimum}")
        return value

    return parse


def _dataset_parser(commands) -> None:
    dataset = commands.add_parser(
        "dataset", help="the dataset routes (/v1/datasets) through ToolboxDatasetClient"
    )
    routes = dataset.add_subparsers(dest="route", required=True)

    def route(name: str, help_text: str, *, split: bool = False, revision: bool = True):
        parser = routes.add_parser(name, help=help_text)
        if name != "list":
            parser.add_argument("dataset_id")
        if split:
            parser.add_argument("split")
        if revision:
            parser.add_argument("--revision", help="dataset revision (default: the current one)")
        return parser

    route("list", "every dataset the Toolbox mirrors", revision=False)
    route("describe", "one dataset")
    route("splits", "the splits of a dataset")
    items = route("items", "the items of a split", split=True)
    items.add_argument("--limit", type=_count(0), help="at most this many items")
    items.add_argument("--offset", type=_count(0), default=0, help="skip this many items")
    items.add_argument(
        "--all",
        action="store_true",
        help=f"read every page ({MAX_PAGE_SIZE} items each), up to --limit if given",
    )
    item = route("item", "one item", split=True)
    item.add_argument("item_id")
    artifact = route("artifact", "write one artifact of an item to a file", split=True)
    artifact.add_argument("item_id")
    artifact.add_argument("path", help="the artifact's path in the item")
    artifact.add_argument("output", type=Path, help="file to write; its directory must exist")
    sample = route("sample", "a sample of a split (not retried: one attempt)", split=True)
    sample.add_argument("--n", type=_count(1), default=5, help="sample size (default 5)")
    sync = route("sync", "re-mirror a dataset's artifacts in the Toolbox")
    sync.add_argument("--split", help="only this split")


def _read_api_key(path: str | None, stdin: TextIO) -> str:
    if path is None:
        return ""
    text = stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
    return text.strip()


def _artifact_id(value: str) -> str:
    if not ARTIFACT_ID_RE.fullmatch(value):
        raise ValueError(t("not an artifact id: {value!r}").format(value=value))
    return value


def _input_file(path: Path) -> Path:
    if not path.is_file():
        raise ValueError(t("not a file: {path!r}").format(path=str(path)))
    return path


def executable_capability(capability_id: str) -> ToolboxCapability:
    """The registry entry ``run`` can call, or ``ValueError`` saying why not."""
    spec = TOOLBOX_CAPABILITIES.get(capability_id)
    if spec is None:
        raise ValueError(
            t(
                "{capability_id!r} is not in the SDK's capability registry; the SDK "
                "calls only the contracts it was written against"
            ).format(capability_id=capability_id)
        )
    if spec.transport != "execute":
        raise ValueError(
            t(
                "{capability_id} is a REST capability, not an :execute one; use the "
                "'{command}' command"
            ).format(capability_id=capability_id, command=REST_COMMANDS[capability_id])
        )
    return spec


@dataclass(frozen=True)
class _Box:
    """A ``--box`` with its ``--origin``: what ``best_effort_clip`` reads."""

    left: float
    top: float
    right: float
    bottom: float
    coord_origin: str | None


def _box(text: str, origin: str | None) -> _Box:
    try:
        edges = [float(value) for value in text.split(",")]
    except ValueError:
        edges = []
    if len(edges) != 4:
        raise ValueError(
            t("--box takes four numbers, LEFT,TOP,RIGHT,BOTTOM: {text!r}").format(text=text)
        )
    return _Box(edges[0], edges[1], edges[2], edges[3], coord_origin=origin)


def formula_document(chain: FormulaChain) -> dict[str, Any]:
    """The JSON the ``formula`` command prints: every step and its result."""
    crop = chain.crop
    return {
        "crop": {
            "page_number": crop.page_number,
            "clip": list(crop.clip) if crop.clip is not None else None,
            "size_bytes": len(crop.image) if crop.image is not None else None,
            "reason": crop.reason,
        },
        "candidates": (
            [asdict(candidate) for candidate in chain.recognition.recognition.candidates]
            if chain.recognition is not None
            else None
        ),
        "latex": chain.latex,
        "mathml": chain.speech.mathml if chain.speech is not None else None,
        "verbalization": chain.speech.verbalization if chain.speech is not None else None,
        "steps": [asdict(step) for step in chain.steps],
    }


def _candidate_text(text: str | None, path: Path | None) -> str:
    if path is not None:
        return _input_file(path).read_text(encoding="utf-8")
    return text if text is not None else ""


def judge_document(chain: PageJudgementChain) -> dict[str, Any]:
    """The JSON the ``judge`` command prints: the rendered page, judgement and steps."""
    page = chain.page
    judgement = chain.judgement
    return {
        "page": {
            "page_number": page.page_number,
            "size_bytes": len(page.image),
        },
        "p_b": judgement.p_b,
        "p_b_ab": judgement.p_b_ab,
        "p_a_ba": judgement.p_a_ba,
        "model": judgement.model,
        "document": judgement.document,
        "steps": [asdict(step) for step in chain.steps],
    }


def _parameters(text: str | None) -> dict[str, Any] | None:
    if text is None:
        return None
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(t("--parameters is not valid JSON: {exc}").format(exc=exc)) from exc
    if not isinstance(value, dict):
        raise ValueError(t("--parameters must be a JSON object"))
    return value


def catalog_document(endpoint: ToolboxEndpoint, snapshot: CatalogSnapshot) -> dict:
    """The JSON the ``catalog`` command prints."""
    return {
        "endpoint": endpoint.base_url,
        "revision": snapshot.revision,
        "capabilities": {
            capability_id: sorted(versions)
            for capability_id, versions in sorted(snapshot.capabilities.items())
        },
        "providers": {
            provider: sorted(capabilities)
            for provider, capabilities in sorted(snapshot.bindings.items())
        },
    }


class _Context:
    """What every command needs: endpoints, key, timeout and the output streams."""

    def __init__(
        self,
        endpoints: tuple[ToolboxEndpoint, ...],
        api_key: str,
        timeout: float | None,
        stdout: TextIO,
        stderr: TextIO,
    ) -> None:
        self.endpoints = endpoints
        self.api_key = api_key
        self.timeout = timeout
        self.stdout = stdout
        self.stderr = stderr

    def report_failover(self, endpoint: ToolboxEndpoint, error: ToolboxError) -> None:
        # Called for each endpoint that failed, the last one included, so it
        # does not promise another attempt: the final error, if any, follows.
        self.stderr.write(
            t("warning: endpoint {base_url} failed: {error_type}: {error}").format(
                base_url=endpoint.base_url, error_type=type(error).__name__, error=error
            )
            + "\n"
        )

    def client(self, cls: type[ToolboxCapabilityClient], **kwargs: Any):
        return cls(
            endpoints=self.endpoints,
            api_key=self.api_key,
            timeout_seconds=self.timeout,
            on_failover=self.report_failover,
            **kwargs,
        )


async def _catalog(ctx: _Context) -> None:
    snapshot = await read_catalog(
        ctx.endpoints[0],
        timeout_seconds=ctx.timeout or CATALOG_TIMEOUT_SECONDS,
        api_key=ctx.api_key,
    )
    json.dump(catalog_document(ctx.endpoints[0], snapshot), ctx.stdout, indent=2)
    ctx.stdout.write("\n")


async def _run(
    ctx: _Context,
    spec: ToolboxCapability,
    *,
    provider: str | None,
    file_path: Path | None,
    artifact_id: str | None,
    language: str | None,
    parameters: dict[str, Any] | None,
    no_cache: bool,
) -> None:
    provider = provider or (
        PROVIDER_DEFAULTS.get(spec.provider_key) if spec.provider_key else None
    )
    if not provider:
        raise ValueError(
            t("{capability_id} has no default provider; pass --provider").format(
                capability_id=spec.id
            )
        )
    client = ctx.client(ToolboxCapabilityClient, provider=provider)
    try:
        # The base client's call: the registry check, failover, retries for
        # idempotent capabilities and the typed errors of every client.
        envelope = await client._execute(
            spec.id,
            provider=provider,
            file_path=file_path,
            artifact_id=artifact_id,
            language=language,
            parameters=parameters,
            no_cache=no_cache,
        )
    finally:
        await client.close()
    json.dump(envelope, ctx.stdout, indent=2, ensure_ascii=False)
    ctx.stdout.write("\n")


async def _upload(ctx: _Context, file_path: Path) -> None:
    client = ctx.client(ToolboxArtifactClient)
    try:
        artifact_id = await client.upload(file_path)
    finally:
        await client.close()
    ctx.stdout.write(f"{artifact_id}\n")


def _write_atomically(output: Path, data: bytes) -> None:
    """Write ``data`` next to ``output`` and move it in place; no partial file."""
    fd, name = tempfile.mkstemp(dir=output.parent, prefix=f".{output.name}.", suffix=".part")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(name, output)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise


async def _dataset(ctx: _Context, args: argparse.Namespace) -> None:
    client = ctx.client(ToolboxDatasetClient)
    try:
        if args.route == "list":
            result: Any = await client.list_datasets()
        elif args.route == "describe":
            result = await client.describe_dataset(args.dataset_id, args.revision)
        elif args.route == "splits":
            result = await client.list_splits(args.dataset_id, args.revision)
        elif args.route == "items" and args.all:
            result = await client.list_all_items(
                args.dataset_id, args.split, revision=args.revision, limit=args.limit
            )
        elif args.route == "items":
            result = await client.list_items(
                args.dataset_id,
                args.split,
                args.revision,
                limit=100 if args.limit is None else args.limit,
                offset=args.offset,
            )
        elif args.route == "item":
            result = await client.get_item(
                args.dataset_id, args.split, args.item_id, args.revision
            )
        elif args.route == "artifact":
            data = await client.get_dataset_artifact(
                args.dataset_id, args.split, args.item_id, args.path, args.revision
            )
            _write_atomically(args.output, data)
            ctx.stdout.write(f"{args.output}\n")
            return
        elif args.route == "sample":
            result = await client.sample_dataset(
                args.dataset_id, args.split, args.revision, n=args.n
            )
        else:
            result = await client.sync_dataset(
                args.dataset_id,
                args.revision,
                split=args.split,
                timeout_seconds=ctx.timeout,
            )
    finally:
        await client.close()
    json.dump(result, ctx.stdout, indent=2, ensure_ascii=False)
    ctx.stdout.write("\n")


async def _formula(ctx: _Context, args: argparse.Namespace, box: _Box) -> None:
    pdf = ctx.client(ToolboxPdfClient)
    # ``math.recognize@2`` binds its own provider, on its own key, so the
    # capability version the formula command calls is the one selected.
    recognize = (
        {"recognize_v2_provider": args.recognize_provider}
        if args.recognize_provider
        else {}
    )
    math = ctx.client(
        ToolboxMathClient, transform_provider=args.transform_provider, **recognize
    )
    try:
        chain = await _formula_chain(
            pdf,
            math,
            args.file,
            artifact_id=args.artifact,
            page_number=args.page,
            box=box,
            candidate=args.candidate,
            dpi=args.dpi,
            language=args.language,
            use_remote_cache=False if args.no_cache else None,
        )
    finally:
        await pdf.close()
        await math.close()
    if args.crop_output is not None and chain.crop.image is not None:
        _write_atomically(args.crop_output, chain.crop.image)
    json.dump(formula_document(chain), ctx.stdout, indent=2, ensure_ascii=False)
    ctx.stdout.write("\n")


async def _judge(
    ctx: _Context,
    args: argparse.Namespace,
    candidate_a: str,
    candidate_b: str,
) -> None:
    render = {"provider": args.render_provider} if args.render_provider else {}
    adjudicate_kwargs = {"provider": args.provider} if args.provider else {}
    pdf = ctx.client(ToolboxPdfClient, **render)
    adjudicate = ctx.client(ToolboxAdjudicateClient, **adjudicate_kwargs)
    try:
        # The command keeps the composition of the deprecated alias. Its user
        # reads the command's own notice, not one about a call they did not write.
        chain = await _page_judgement(
            pdf,
            adjudicate,
            args.file,
            artifact_id=args.artifact,
            page_number=args.page,
            candidate_a=candidate_a,
            candidate_b=candidate_b,
            prompt=args.prompt,
            dpi=args.dpi,
            max_side=args.max_side,
            use_remote_cache=False if args.no_cache else None,
        )
    finally:
        await pdf.close()
        await adjudicate.close()
    if args.page_output is not None:
        _write_atomically(args.page_output, chain.page.image)
    json.dump(judge_document(chain), ctx.stdout, indent=2, ensure_ascii=False)
    ctx.stdout.write("\n")


async def _download(ctx: _Context, artifact_id: str, output: Path) -> None:
    client = ctx.client(ToolboxArtifactClient)
    try:
        await client.download(artifact_id, output)
    finally:
        await client.close()
    ctx.stdout.write(f"{output}\n")


def main(
    argv: Sequence[str] | None = None,
    *,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    """Run the command line; returns the exit status."""
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    stderr = stderr or sys.stderr
    args = _parser(stderr).parse_args(argv)
    try:
        # Every argument is checked before the first request.
        if args.timeout is not None and args.timeout <= 0:
            raise ValueError(t("--timeout must be positive"))
        ctx = _Context(
            parse_endpoints(args.endpoint),
            _read_api_key(args.api_key_file, stdin),
            args.timeout,
            stdout,
            stderr,
        )
        if args.command == "catalog":
            asyncio.run(_catalog(ctx))
        elif args.command == "run":
            spec = executable_capability(args.capability)
            asyncio.run(
                _run(
                    ctx,
                    spec,
                    provider=args.provider,
                    file_path=_input_file(args.file) if args.file else None,
                    artifact_id=_artifact_id(args.artifact) if args.artifact else None,
                    language=args.language,
                    parameters=_parameters(args.parameters),
                    no_cache=args.no_cache,
                )
            )
        elif args.command == "upload":
            asyncio.run(_upload(ctx, _input_file(args.file)))
        elif args.command == "dataset":
            if args.route == "items" and args.all and args.offset:
                raise ValueError(t("--offset does not apply with --all"))
            asyncio.run(_dataset(ctx, args))
        elif args.command == "formula":
            if args.file:
                _input_file(args.file)
            if args.artifact:
                _artifact_id(args.artifact)
            if args.page < 1:
                raise ValueError(t("--page is 1-based"))
            if args.candidate < 1:
                raise ValueError(t("--candidate is 1-based"))
            if args.dpi <= 0:
                raise ValueError(t("--dpi must be positive"))
            asyncio.run(_formula(ctx, args, _box(args.box, args.origin)))
        elif args.command == "judge":
            if args.file:
                _input_file(args.file)
            if args.artifact:
                _artifact_id(args.artifact)
            if args.page < 1:
                raise ValueError(t("--page is 1-based"))
            if args.dpi <= 0:
                raise ValueError(t("--dpi must be positive"))
            if args.max_side <= 0:
                raise ValueError(t("--max-side must be positive"))
            if not args.prompt.strip():
                raise ValueError(t("--prompt must not be empty"))
            candidate_a = _candidate_text(args.candidate_a, args.candidate_a_file)
            candidate_b = _candidate_text(args.candidate_b, args.candidate_b_file)
            asyncio.run(_judge(ctx, args, candidate_a, candidate_b))
        else:
            asyncio.run(_download(ctx, _artifact_id(args.artifact_id), args.output))
    except ToolboxError as exc:
        stderr.write(
            t("error: {error_type}: {error}").format(error_type=type(exc).__name__, error=exc)
            + "\n"
        )
        return EXIT_FAILED
    except ValueError as exc:
        stderr.write(t("error: {error}").format(error=exc) + "\n")
        return EXIT_USAGE
    except OSError as exc:
        stderr.write(
            t("error: {error_type}: {error}").format(error_type=type(exc).__name__, error=exc)
            + "\n"
        )
        return EXIT_FAILED
    return EXIT_OK


__all__ = [
    "CATALOG_TIMEOUT_SECONDS",
    "DEPRECATED_COMMANDS",
    "REST_COMMANDS",
    "catalog_document",
    "executable_capability",
    "formula_document",
    "judge_document",
    "main",
]
