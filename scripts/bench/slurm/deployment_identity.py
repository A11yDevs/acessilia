"""Collect non-secret fingerprints for the local Toolbox Slurm deployment."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import stat
import subprocess
import sys
from pathlib import Path

_SOURCE_SUFFIXES = {".cfg", ".ini", ".json", ".md", ".py", ".sh", ".toml", ".yaml", ".yml"}


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _git(root: Path, *args: str) -> bytes:
    try:
        result = subprocess.run(
            ["git", *args], cwd=root, check=True, capture_output=True, timeout=10
        )
    except (OSError, subprocess.SubprocessError) as exc:
        command = " ".join(args)
        raise RuntimeError(f"could not verify Toolbox source identity: git {command} failed") from exc
    return result.stdout


def _source_fingerprint(root: Path) -> str:
    if _git(root, "rev-parse", "--show-prefix").strip():
        raise RuntimeError("could not verify Toolbox source identity: expected the repository root")
    status = _git(root, "status", "--porcelain", "--untracked-files=all")
    diff = _git(root, "diff", "--no-ext-diff", "--no-textconv", "--binary", "HEAD")
    untracked = _git(root, "ls-files", "--others", "--exclude-standard", "-z")
    untracked_hashes = {}
    for raw_path in untracked.split(b"\0"):
        if not raw_path:
            continue
        path = root / os.fsdecode(raw_path)
        relative = path.relative_to(root)
        if (
            path.suffix.lower() in _SOURCE_SUFFIXES
            and not any(part == "var" or part == ".venv" or part.startswith(".venv-")
                        for part in relative.parts)
        ):
            try:
                if stat.S_ISREG(path.stat().st_mode):
                    untracked_hashes[relative.as_posix()] = _sha256(path.read_bytes())
            except OSError as exc:
                raise RuntimeError(
                    f"could not verify Toolbox source identity: could not inspect {relative}"
                ) from exc
    return _sha256(
        json.dumps(
            {
                "revision": _git(root, "rev-parse", "--verify", "HEAD").decode("ascii"),
                "status": status.decode("utf-8", errors="replace"),
                "diff_sha256": _sha256(diff),
                "untracked_sha256": untracked_hashes,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    )


def _package_versions(python: Path) -> list[dict[str, str]]:
    if not python.is_file():
        return []
    package_script = """\
import importlib.metadata as metadata
import json

packages = sorted(
    (
        {"name": distribution.metadata.get("Name", ""), "version": distribution.version}
        for distribution in metadata.distributions()
    ),
    key=lambda package: (package["name"].lower(), package["version"]),
)
print(json.dumps(packages, separators=(",", ":")))
"""
    result = subprocess.run(
        [str(python), "-c", package_script],
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if result.returncode != 0:
        raise RuntimeError(f"could not inspect installed packages in {python}")
    packages = json.loads(result.stdout)
    if not isinstance(packages, list):
        raise RuntimeError(f"package inventory is invalid for {python}")
    return packages


def _hash_file(path: Path) -> str | None:
    if not path.is_file():
        return None
    hasher = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def _model_metadata_inventory(path: Path) -> dict[str, object]:
    if not path.is_dir():
        return {"available": False}
    entries = []
    total_bytes = 0
    try:
        for file_path in sorted(item for item in path.rglob("*") if item.is_file()):
            stat = file_path.stat()
            entries.append(
                {
                    "path": file_path.relative_to(path).as_posix(),
                    "size_bytes": stat.st_size,
                    "mtime_ns": stat.st_mtime_ns,
                }
            )
            total_bytes += stat.st_size
    except OSError as exc:
        return {"available": False, "error": type(exc).__name__}
    encoded = json.dumps(entries, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {
        "available": True,
        "file_count": len(entries),
        "total_bytes": total_bytes,
        "inventory_sha256": _sha256(encoded),
    }


def _mineru_model_inventory(config_path: Path) -> dict[str, object]:
    try:
        configuration = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError("could not read the MinerU model configuration") from exc
    model_dirs = configuration.get("models-dir") if isinstance(configuration, dict) else None
    if not isinstance(model_dirs, dict):
        raise RuntimeError("MinerU model configuration has no models-dir mapping")

    inventories: dict[str, object] = {}
    for name, raw_path in sorted(model_dirs.items()):
        if not isinstance(raw_path, str) or not raw_path:
            continue
        path = Path(raw_path).expanduser()
        if not path.is_absolute():
            path = config_path.parent / path
        inventories[name] = _model_metadata_inventory(path.resolve())
    if not inventories:
        raise RuntimeError("MinerU model configuration has no local model directories")
    return inventories


def _effective_configuration() -> dict[str, str]:
    excluded_names = (
        "KEY", "TOKEN", "SECRET", "PASSWORD", "CREDENTIAL", "AUTH",
        "BASE_URL", "BASE_URLS", "SERVE_URL",
    )
    prefixes = ("TOOLBOX_", "DOCLING_", "MINERU_", "OMP_", "CUDA_", "HF_")
    values = {
        name: value
        for name, value in os.environ.items()
        if name.startswith(prefixes)
        and name != "CUDA_VISIBLE_DEVICES"
        and not any(part in name.upper() for part in excluded_names)
    }
    visible_devices = os.environ.get("CUDA_VISIBLE_DEVICES")
    if visible_devices is not None:
        # Slurm may assign different device indices to equivalent jobs.
        values["CUDA_VISIBLE_DEVICE_COUNT"] = str(
            sum(device.strip() not in {"", "-1"} for device in visible_devices.split(","))
        )
    encoded = json.dumps(values, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {"sha256": _sha256(encoded)}


def _gpu_identity() -> list[dict[str, str]]:
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,driver_version", "--format=csv,noheader"],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    if result.returncode != 0:
        return []
    return [
        {"model": fields[0].strip(), "driver_version": fields[1].strip()}
        for line in result.stdout.splitlines()
        if len(fields := line.split(",", 1)) == 2
    ]


def _cpu_model(cpuinfo_path: Path = Path("/proc/cpuinfo")) -> str:
    model = platform.processor().strip()
    if model:
        return model
    try:
        lines = cpuinfo_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return "not_observed"
    observed: dict[str, str] = {}
    for line in lines:
        key, separator, value = line.partition(":")
        if not separator:
            continue
        normalized_key = key.strip().lower()
        if normalized_key in {"model name", "hardware", "cpu model"}:
            observed.setdefault(normalized_key, value.strip())
    return (
        observed.get("model name")
        or observed.get("hardware")
        or observed.get("cpu model")
        or "not_observed"
    )


def collect(toolbox_root: Path, provider: str) -> dict[str, object]:
    providers_config = os.environ.get("TOOLBOX_PROVIDERS_CONFIG")
    if not providers_config:
        raise RuntimeError("TOOLBOX_PROVIDERS_CONFIG is not set")
    config_files = {"providers": Path(providers_config)}
    if provider == "mineru":
        mineru_config = os.environ.get("MINERU_TOOLS_CONFIG_JSON")
        if not mineru_config:
            raise RuntimeError("MINERU_TOOLS_CONFIG_JSON is not set for the MinerU provider")
        config_files["mineru_tools"] = Path(mineru_config)
    configurations = {}
    for name, path in config_files.items():
        file_hash = _hash_file(path)
        if file_hash is None:
            raise RuntimeError(f"configured provider file is missing: {path}")
        configurations[name] = {"name": path.name, "sha256": file_hash}

    toolbox_python = toolbox_root / ".venv" / "bin" / "python"
    provider_python = toolbox_root / f".venv-{provider}" / "bin" / "python"
    if not toolbox_python.is_file() or not provider_python.is_file():
        raise RuntimeError("the Toolbox or provider virtual environment is missing")

    docling_model_path = os.environ.get("DOCLING_ARTIFACTS_PATH")
    # Slurm uses local model paths. A MinerU path may point into a specific
    # Hugging Face snapshot in the shared cache.
    model_inventory = {
        "mineru_model_dirs": (
            _mineru_model_inventory(config_files["mineru_tools"])
            if provider == "mineru"
            else {"available": False}
        ),
        "docling_artifacts": (
            _model_metadata_inventory(Path(docling_model_path))
            if provider == "docling" and docling_model_path
            else {"available": False}
        ),
    }
    model_bytes = json.dumps(model_inventory, sort_keys=True, separators=(",", ":"))
    gpu = _gpu_identity()
    return {
        "toolbox_source_sha256": _source_fingerprint(toolbox_root),
        "provider": provider,
        "installed_packages": {
            "toolbox": _package_versions(toolbox_python),
            "provider": _package_versions(provider_python),
        },
        "provider_configurations": configurations,
        "effective_configuration_sha256": _effective_configuration()["sha256"],
        "model_inventory_sha256": _sha256(model_bytes.encode("utf-8")),
        "model_inventory": model_inventory,
        "gpu": gpu,
        "cpu_model": _cpu_model(),
    }


def main() -> int:
    if len(sys.argv) != 3:
        print("usage: deployment_identity.py TOOLBOX_ROOT PROVIDER", file=sys.stderr)
        return 2
    try:
        identity = collect(Path(sys.argv[1]), sys.argv[2])
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        return 1
    print(json.dumps(identity, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
