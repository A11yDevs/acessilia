"""Detect drift between the Toolbox capability catalogue and this core.

The core talks to the Toolbox over HTTP using capability ids and provider ids
that are declared in two different repositories. Nothing in either repository
currently verifies that they still match, so a rename on one side silently
produces a client that can only fail at runtime.

Capabilities are compared with their contract version too: the SDK sends the
exact version it was written against on every execute, so a Toolbox that does
not publish that version fails every call to it.

Idempotency is compared at the exact version too. ADR-0006 allows retries and
failover for idempotent calls only, and #406 makes the SDK client follow the
registry's ``idempotent`` value. Until that client change lands, the registry
records the value and this check keeps it equal to the manifest's, so the
policy will start from the published contract. A missing, null or
non-boolean published value is a failure, never permission to repeat.

Provider defaults are compared as bindings, not only as ids: every default in
``PROVIDER_DEFAULTS`` must serve each capability version the SDK uses it for.
A provider that is still registered, but no longer serves that capability,
would otherwise pass while every call with the default configuration fails
(review of #324).

This script reads the core side from ``libs/sdk/src/acessilia_sdk/toolbox/capabilities.py``
(the allowlist every Toolbox client goes through) and checks it against the
Toolbox, either live (``--url``) or from a captured snapshot (``--snapshot``),
so it can run inside CI without a running Toolbox. Live reads send
``TOOLBOX_API_KEY`` as a Bearer token when it is set.

Usage:
    python scripts/check_capability_contract.py --snapshot tests/fixtures/toolbox-contract.json
    python scripts/check_capability_contract.py --url http://localhost:8002

Exit status is 0 when the contract holds, 1 when any drift is reported.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
REGISTRY_PATH = (
    REPO_ROOT / "libs" / "sdk" / "src" / "acessilia_sdk" / "toolbox" / "capabilities.py"
)
REGISTRY_MODULE = "acessilia_sdk.toolbox.capabilities"

# Capabilities that the Toolbox implements internally and that the core must
# never call directly: they belong to the Toolbox's own orchestration.
INTERNAL_CAPABILITIES = frozenset({"cache.get", "cache.put"})

#: Marks a capability version whose contract entry has no ``idempotent``.
_MISSING = object()


@dataclass
class CoreContract:
    """What the core believes the Toolbox exposes."""

    #: capability id -> modules that declare it
    capabilities: dict[str, set[str]] = field(default_factory=dict)
    #: capability id -> the exact contract versions the SDK sends on execute;
    #: an id may be selected at several of them (#1131)
    versions: dict[str, set[int]] = field(default_factory=dict)
    #: provider id -> settings attribute default that points at it
    providers: dict[str, set[str]] = field(default_factory=dict)
    #: (capability id, version) -> ``idempotent`` in the SDK registry
    idempotent: dict[tuple[str, int], bool] = field(default_factory=dict)
    #: (capability id, contract version, default provider id, setting name)
    #: for every capability whose provider comes from ``PROVIDER_DEFAULTS``
    default_bindings: set[tuple[str, int, str, str]] = field(default_factory=set)


@dataclass
class ToolboxContract:
    capabilities: dict[str, set[str]]
    providers: dict[str, set[str]]
    #: capability id -> published versions; an entry without one is version 1
    versions: dict[str, set[int]] = field(default_factory=dict)
    #: (capability id, version) -> providers that serve that version
    bindings: dict[tuple[str, int], set[str]] = field(default_factory=dict)
    #: (capability id, version) -> the published ``idempotent`` value, as is:
    #: anything but a bool (missing, null, a string) is reported, not coerced
    idempotent: dict[tuple[str, int], object] = field(default_factory=dict)


def _load_registry():
    # Loaded by path: the registry is pure data and must not pull in settings,
    # HTTP clients or a .env file just to be compared.
    spec = importlib.util.spec_from_file_location(
        "toolbox_capabilities", REGISTRY_PATH
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def read_core_contract() -> CoreContract:
    registry = _load_registry()
    contract = CoreContract()

    for capability in registry.TOOLBOX_CAPABILITY_VERSIONS.values():
        contract.capabilities.setdefault(capability.id, set()).add(
            REGISTRY_MODULE
        )
        contract.versions.setdefault(capability.id, set()).add(
            capability.contract_version
        )
        contract.idempotent[(capability.id, capability.contract_version)] = (
            capability.idempotent
        )

    defaults = {**registry.PROVIDER_DEFAULTS, **registry.ROUTE_PROVIDER_DEFAULTS}
    for setting, default in defaults.items():
        contract.providers.setdefault(default, set()).add(setting.upper())

    # Route defaults (the VLM gateway) serve an HTTP route, not a capability,
    # so only capability provider keys have a binding to check.
    for capability in registry.TOOLBOX_CAPABILITY_VERSIONS.values():
        if capability.provider_key is None:
            continue
        contract.default_bindings.add(
            (
                capability.id,
                capability.contract_version,
                registry.PROVIDER_DEFAULTS[capability.provider_key],
                capability.provider_key.upper(),
            )
        )

    return contract


def read_toolbox_live(url: str) -> ToolboxContract:
    capabilities = _fetch(f"{url.rstrip('/')}/v1/capabilities")
    providers = _fetch(f"{url.rstrip('/')}/v1/providers")
    return _from_payloads(capabilities, providers)


def read_toolbox_snapshot(path: Path) -> ToolboxContract:
    payload = json.loads(path.read_text(encoding="utf-8"))
    return _from_payloads(payload["capabilities"], payload["providers"])


def _fetch(url: str) -> object:
    request = urllib.request.Request(url)
    api_key = os.getenv("TOOLBOX_API_KEY", "")
    if api_key:
        request.add_header("Authorization", f"Bearer {api_key}")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)
    except (urllib.error.URLError, TimeoutError) as exc:
        raise SystemExit(f"cannot reach the Toolbox at {url}: {exc}")


def _from_payloads(capabilities: object, providers: object) -> ToolboxContract:
    caps: dict[str, set[str]] = {}
    versions: dict[str, set[int]] = {}
    bindings: dict[tuple[str, int], set[str]] = {}
    idempotent: dict[tuple[str, int], object] = {}
    for entry in capabilities or []:
        if isinstance(entry, dict) and entry.get("id"):
            capability = str(entry["id"])
            version = int(entry.get("version") or 1)
            served_by = {str(item) for item in (entry.get("providers") or [])}
            caps.setdefault(capability, set()).update(served_by)
            versions.setdefault(capability, set()).add(version)
            bindings.setdefault((capability, version), set()).update(served_by)
            execution = entry.get("execution")
            if isinstance(execution, dict) and "idempotent" in execution:
                idempotent[(capability, version)] = execution["idempotent"]

    provs: dict[str, set[str]] = {}
    for entry in providers or []:
        if isinstance(entry, dict) and entry.get("id"):
            provs[str(entry["id"])] = {
                str(item) for item in (entry.get("capabilities") or [])
            }
    return ToolboxContract(
        capabilities=caps,
        providers=provs,
        versions=versions,
        bindings=bindings,
        idempotent=idempotent,
    )


def compare(
    core: CoreContract, toolbox: ToolboxContract
) -> tuple[list[str], list[str]]:
    failures: list[str] = []
    notes: list[str] = []

    missing_caps = sorted(set(core.capabilities) - set(toolbox.capabilities))
    for capability in missing_caps:
        modules = ", ".join(sorted(core.capabilities[capability]))
        failures.append(
            f"core consumes capability {capability!r} ({modules}) "
            f"but the Toolbox does not expose it"
        )

    for capability in sorted(set(core.capabilities) & set(toolbox.capabilities)):
        published = toolbox.versions.get(capability, {1})
        for version in sorted(core.versions.get(capability, {1})):
            if version not in published:
                failures.append(
                    f"core sends {capability}@{version} but the Toolbox publishes "
                    + ", ".join(
                        f"{capability}@{item}" for item in sorted(published)
                    )
                )

    # At the version the SDK sends: another version's value never stands in.
    for capability, version in sorted(core.idempotent):
        if version not in toolbox.versions.get(capability, {1}):
            continue
        expected = core.idempotent[(capability, version)]
        published = toolbox.idempotent.get((capability, version), _MISSING)
        if published is _MISSING:
            failures.append(
                f"the Toolbox publishes no execution.idempotent for {capability}@{version}"
            )
        elif not isinstance(published, bool):
            failures.append(
                f"the Toolbox publishes execution.idempotent={published!r} for "
                f"{capability}@{version}, which is not a boolean"
            )
        elif published != expected:
            failures.append(
                f"the SDK registry has idempotent={expected} for {capability}@{version}, "
                f"but the Toolbox publishes {published}"
            )

    missing_providers = sorted(set(core.providers) - set(toolbox.providers))
    for provider in missing_providers:
        settings = ", ".join(sorted(core.providers[provider]))
        failures.append(
            f"core default for {settings} points at provider {provider!r} "
            f"which the Toolbox does not register"
        )

    # Only bindings whose capability is exposed, whose provider is registered
    # and whose version is published: the checks above already report each of
    # the other cases once. A missing capability is skipped explicitly, because
    # ``toolbox.versions.get(capability, {1})`` would read it as version 1.
    for capability, version, provider, setting in sorted(core.default_bindings):
        if capability in missing_caps or provider not in toolbox.providers:
            continue
        if version not in toolbox.versions.get(capability, {1}):
            continue
        serves_version = provider in toolbox.bindings.get((capability, version), set())
        declares_capability = capability in toolbox.providers[provider]
        if not (serves_version and declares_capability):
            failures.append(
                f"core default for {setting} points at provider {provider!r}, "
                f"which does not serve {capability}@{version}"
            )

    provider_caps = {
        capability
        for capabilities in toolbox.providers.values()
        for capability in capabilities
    }
    unknown = sorted(provider_caps - set(toolbox.capabilities) - INTERNAL_CAPABILITIES)
    for capability in unknown:
        failures.append(
            f"Toolbox providers declare capability {capability!r} "
            f"but no capability manifest exposes it"
        )

    unconsumed = sorted(
        set(toolbox.capabilities)
        - set(core.capabilities)
        - set(INTERNAL_CAPABILITIES)
    )
    if unconsumed:
        notes.append(
            "capabilities exposed by the Toolbox with no client in the SDK: "
            + ", ".join(unconsumed)
        )

    return failures, notes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--url", help="base URL of a running Toolbox")
    source.add_argument("--snapshot", type=Path, help="captured contract JSON")
    args = parser.parse_args(argv)

    core = read_core_contract()
    toolbox = (
        read_toolbox_live(args.url)
        if args.url
        else read_toolbox_snapshot(args.snapshot)
    )

    failures, notes = compare(core, toolbox)

    print(f"core capabilities: {len(core.capabilities)}")
    print(f"core provider defaults: {len(core.providers)}")
    print(f"toolbox capabilities: {len(toolbox.capabilities)}")
    print(f"toolbox providers: {len(toolbox.providers)}")

    for note in notes:
        print(f"\nnote: {note}")

    if failures:
        print(f"\n{len(failures)} contract violation(s):", file=sys.stderr)
        for failure in failures:
            print(f"  - {failure}", file=sys.stderr)
        return 1

    print("\ncapability contract holds")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
