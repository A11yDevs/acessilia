"""Start an isolated loopback Toolbox for normalization qualification only.

Run with the pinned Toolbox virtual environment, not the application's Python.
The Core never imports this development-only server or the Toolbox package.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--toolbox-root", required=True, type=Path)
    parser.add_argument("--storage-root", required=True, type=Path)
    parser.add_argument("--redis-url", default="redis://127.0.0.1:18795")
    parser.add_argument("--port", type=int, default=18794)
    parser.add_argument("--pid-file", type=Path)
    args = parser.parse_args()
    os.environ.setdefault("TOOLBOX_API_KEY", "normalization-benchmark")

    import uvicorn
    from acessilia_toolbox.api.app import create_app
    from acessilia_toolbox.core.capability import CapabilityRegistry
    from acessilia_toolbox.core.provider import ProviderDescriptor, ProviderRegistry
    from acessilia_toolbox.providers.cache import RedisExecutionCache
    from acessilia_toolbox.providers.storage import FilesystemArtifactStore

    app = create_app(
        CapabilityRegistry.from_directory(args.toolbox_root / "capabilities"),
        ProviderRegistry([ProviderDescriptor(
            id="docstruct-text", version="1.0.0", transport="in_process",
            capabilities=["document.text.normalize"], media_types=["application/json"],
        )]),
        cache=RedisExecutionCache(ProviderDescriptor(
            id="qualification-cache", transport="redis", endpoint=args.redis_url,
            capabilities=["cache"], config={"ttl_seconds": 3600},
        )),
        store=FilesystemArtifactStore(args.storage_root),
    )
    if args.pid_file is not None:
        args.pid_file.write_text(str(os.getpid()), encoding="utf-8")
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
