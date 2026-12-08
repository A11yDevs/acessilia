"""Opt-in real deploy-image qualification; run through test-heavy, see runbook.

Uses only the standard library on the host. No pytest fixtures, monkeypatches,
provider calls, host reboot or power-loss experiments. Images must be prebuilt.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import time
import unittest
import uuid

SOURCE_ID = "2026-10-16 14:45:20 555e07ef33f69a0957d24d8e555b702464a131d6f1607f4c3c1e4551e8e6ca76"
QUALIFIED = "acessilia-core:sqlite-qualified"
UNQUALIFIED = "acessilia-core:sqlite-unqualified"
PROBE = """
import hashlib, json, os, sqlite3, sys, _sqlite3
c = sqlite3.connect(':memory:')
manifest = json.load(open(os.environ['ACESSILIA_SQLITE_BUILD_MANIFEST']))
paths = {line.split(maxsplit=5)[5].strip() for line in open('/proc/self/maps') if 'libsqlite3.so' in line}
if len(paths) != 1:
    raise SystemExit('ambiguous mapped SQLite library')
library = paths.pop()
library_sha256 = hashlib.sha256(open(library, 'rb').read()).hexdigest()
print(json.dumps(dict(executable=sys.executable, extension=_sqlite3.__file__,
    module=list(sqlite3.sqlite_version_info), library=library,
    library_sha256=library_sha256, manifest=manifest,
    version=c.execute('SELECT sqlite_version()').fetchone()[0],
    source_id=c.execute('SELECT sqlite_source_id()').fetchone()[0],
    maps=[line.strip() for line in open('/proc/self/maps') if 'libsqlite3' in line])))
"""


def docker(*args: str, timeout: int = 90) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)


class ImageQualification(unittest.TestCase):
    def checked(self, *args: str) -> str:
        result = docker(*args)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout.strip()

    def test_effective_library_and_provenance_for_both_python_executables(self):
        for executable in ("/usr/local/bin/python", "/app/.venv/bin/python"):
            with self.subTest(executable=executable):
                data = json.loads(self.checked("run", "--rm", QUALIFIED, executable, "-c", PROBE))
                self.assertEqual(data["module"], [3, 54, 1])
                self.assertEqual(data["version"], "3.54.1")
                self.assertEqual(data["source_id"], SOURCE_ID)
                self.assertTrue(data["maps"])
                self.assertEqual(data["library_sha256"], data["manifest"]["library_sha256"])
                self.assertEqual(data["source_id"], data["manifest"]["source_id"])
                print(json.dumps(data), flush=True)
        negative = json.loads(self.checked("run", "--rm", UNQUALIFIED, "python", "-c", PROBE))
        self.assertLess(tuple(negative["module"]), (3, 51, 3))
        self.assertNotEqual(negative["source_id"], SOURCE_ID)
        print("negative " + json.dumps(negative), flush=True)

    def test_real_below_floor_writes_refused_before_creating_database_even_optimized(self):
        code = """
from backend.config.settings import settings
from backend.services import operation_journal as j
for verified in (False, True):
    try:
        j.reserve('negative', str(verified), verify_authority=verified)
    except j.SqliteVersionUnsupportedError as error:
        print(error)
    else:
        raise SystemExit('unqualified write admitted')
if settings.db_path.exists():
    raise SystemExit('guard created journal file')
"""
        self.checked("run", "--rm", "-e", "DATA_DIR=/app/var/negative", UNQUALIFIED,
                     "python", "-O", "-c", code)

    def test_startup_refuses_mismatched_build_manifest_with_qualified_engine(self):
        for field, value in (("source_id", "wrong-source"), ("library_sha256", "0" * 64)):
            code = """
import json, os
from pathlib import Path
from backend.config.process_setup import setup_process
manifest = json.loads(Path(os.environ['ACESSILIA_SQLITE_BUILD_MANIFEST']).read_text())
manifest[%r] = %r
Path('/tmp/wrong-build.json').write_text(json.dumps(manifest))
os.environ['ACESSILIA_SQLITE_BUILD_MANIFEST'] = '/tmp/wrong-build.json'
setup_process()
""" % (field, value)
            result = docker("run", "--rm", QUALIFIED, "python", "-O", "-c", code)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("SqliteBuildMismatchError", result.stdout + result.stderr)

    def test_real_startup_fail_closed_for_each_deploy_entrypoint(self):
        commands = (
            (), ("acessilia",),
            ("python", "-m", "uvicorn", "backend.api.app:app", "--host", "0.0.0.0"),
            ("python", "-m", "uvicorn", "frontend.web.app:app", "--host", "0.0.0.0"),
        )
        for command in commands:
            with self.subTest(command=command):
                result = docker("run", "--rm", "-e", "ENABLED_INTERFACES=api,web",
                                "-e", "TOOLBOX_VERIFY_AUTHORITY=false", UNQUALIFIED, *command)
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn("SqliteVersionUnsupportedError", result.stdout + result.stderr)
                self.assertNotIn("Application startup complete", result.stdout + result.stderr)
                print("startup refused " + repr(command), flush=True)

    def test_live_startup_provenance_and_legacy_profile(self):
        scenarios = (
            ((), "http://127.0.0.1:8000/api/v1/health"),
            (("python", "-m", "uvicorn", "backend.api.app:app", "--host", "0.0.0.0"),
             "http://127.0.0.1:8000/api/v1/health"),
            (("python", "-m", "uvicorn", "frontend.web.app:app", "--host", "0.0.0.0"),
             "http://127.0.0.1:8000/"),
        )
        for command, url in scenarios:
            name = "core-sqlite-live-" + uuid.uuid4().hex[:10]
            try:
                self.checked("run", "--rm", "-d", "--name", name,
                             "-e", "ENABLED_INTERFACES=api,web", "-e", "TOOLBOX_VERIFY_AUTHORITY=false",
                             QUALIFIED, *command)
                for _ in range(30):
                    result = docker("exec", name, "curl", "-fsS", url)
                    if result.returncode == 0:
                        break
                    time.sleep(0.5)
                self.assertEqual(result.returncode, 0, self.checked("logs", name))
                logs = docker("logs", name)
                output = logs.stdout + logs.stderr
                self.assertIn("SQLite runtime pid=", output)
                self.assertIn("module=(3, 54, 1) engine=3.54.1 source_id=" + SOURCE_ID, output)
                manifest = json.loads(self.checked(
                    "exec", name, "cat", "/usr/local/share/acessilia/sqlite-build.json"))
                self.assertIn("library_sha256=" + manifest["library_sha256"], output)
                print("live " + repr(command) + "\n" + "\n".join(
                    line for line in output.splitlines() if "SQLite runtime" in line), flush=True)
            finally:
                docker("rm", "-f", name)

    def test_committed_journal_survives_abrupt_process_exit_and_container_replacement(self):
        volume = "core-sqlite-journal-" + uuid.uuid4().hex[:10]
        self.checked("volume", "create", volume)
        mount = volume + ":/app/var"
        seed = """
import sqlite3
from backend.config.settings import settings
settings.data_dir.mkdir(parents=True, exist_ok=True)
with sqlite3.connect(settings.db_path) as c:
    c.execute('CREATE TABLE operation_journal(task_id TEXT, slot TEXT, operation_id TEXT, state TEXT, updated_at REAL, PRIMARY KEY(task_id,slot))')
    c.execute("INSERT INTO operation_journal VALUES('old','slot','original-id','started',1)")
"""
        write = """
import json, os, sqlite3
from backend.config.settings import settings
from backend.services import operation_journal as j
# Keep a connection alive so os._exit leaves real WAL recovery work.
keeper = sqlite3.connect(settings.db_path)
for verified in (False, True):
    slot = str(verified)
    r = j.reserve('qualification', slot, authority='qualified-authority',
                  candidate_operation_id='fixed-' + slot, verify_authority=verified)
    j.mark_submitted('qualification', slot, r.entry.operation_id, authority='qualified-authority')
with j._connection(write=True) as c:
    profile = {p: c.execute('PRAGMA ' + p).fetchone()[0] for p in
               ('journal_mode','synchronous','busy_timeout','foreign_keys','journal_size_limit','mmap_size')}
print(json.dumps(profile), flush=True)
os._exit(137)
"""
        recover = """
import json
from dataclasses import asdict
from backend.services import operation_journal as j
for verified in (False, True):
    slot = str(verified)
    r = j.reserve('qualification', slot, authority='qualified-authority', verify_authority=verified)
    if r.created or r.entry.operation_id != 'fixed-' + slot or r.entry.state != 'submitted' or r.entry.verify_authority != verified:
        raise SystemExit('durable correlation/profile changed: ' + repr(r))
    print(json.dumps(asdict(r.entry)), flush=True)
old = j.lookup('old','slot').entry
if old.operation_id != 'original-id' or old.authority is not None:
    raise SystemExit('legacy row changed')
with j._connection() as c:
    if c.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
        raise SystemExit('integrity check failed')
"""
        try:
            self.checked("run", "--rm", "-v", mount, UNQUALIFIED, "python", "-c", seed)
            result = docker("run", "--rm", "-v", mount, QUALIFIED, "python", "-c", write)
            self.assertEqual(result.returncode, 137, result.stdout + result.stderr)
            profile = json.loads(result.stdout)
            self.assertEqual(profile, dict(journal_mode="wal", synchronous=2, busy_timeout=5000,
                                          foreign_keys=1, journal_size_limit=67108864, mmap_size=0))
            print("live journal pragmas " + result.stdout, flush=True)
            print(self.checked("run", "--rm", "-v", mount, QUALIFIED, "python", "-c", recover), flush=True)
        finally:
            self.checked("volume", "rm", volume)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expected-commit")
    parser.add_argument("--qualified-image", default=QUALIFIED)
    parser.add_argument("--unqualified-image", default=UNQUALIFIED)
    args = parser.parse_args()
    QUALIFIED, UNQUALIFIED = args.qualified_image, args.unqualified_image
    for image in (QUALIFIED, UNQUALIFIED):
        result = docker("image", "inspect", image, "--format", "{{.Id}} {{.Os}}/{{.Architecture}}")
        if result.returncode:
            parser.error(result.stderr)
        print(image + " " + result.stdout.strip(), flush=True)
        if args.expected_commit:
            metadata = docker("image", "inspect", image, "--format", "{{json .Config.Env}}")
            if metadata.returncode or "GIT_COMMIT=" + args.expected_commit not in json.loads(metadata.stdout):
                parser.error("image does not carry the expected GIT_COMMIT: " + image)
    unittest.main(argv=[__file__], verbosity=2)
