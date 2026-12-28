# Staging environment with a systemd timer

You can also read this documentation in **Brazilian Portuguese**: [português brasileiro](homologacao-systemd.pt-br.md)

The staging (homologation) server runs from a **clone of this repository**. The clone holds
the scripts, `docker-compose.staging.yml`, `.env` and `var/`; the containers run the images
CI publishes on GHCR. A **systemd user timer** checks the tracked branch every 5 minutes via
the GitHub API and updates the container once the image of a new commit is published.

Everything goes through `scripts/ops.sh`:

| Command | What it does |
|---------|--------------|
| `./scripts/ops.sh auto-update setup` | Starts the stack and installs the timer |
| `./scripts/ops.sh auto-update status` | Clone branch, tracked branch, timer, last check, health, recent runs |
| `./scripts/ops.sh auto-update check` | Verifies the timer (installed for this clone, enabled, old timer gone), its recent runs (last one succeeded, last check recent, latest commit deployed) and the deployment (branch, container, image, health); exit status 1 on a problem |
| `./scripts/ops.sh auto-update start` | Updates now (what the timer runs) |
| `./scripts/ops.sh track [<branch>]` | Follows a branch: `git pull` of the clone and `TRACK_BRANCH` in `.env`, updates (waiting for a running update) and waits until the services answer; without a branch, pulls the tracked one |
| `./scripts/ops.sh auto-update migrate <dir>` | Moves an install made by the former `setup-homologacao.sh` into the clone |

## Overview

```
Every 5 minutes → acessilia-staging-update.timer (user)
                    ↓
<clone>/scripts/ops.sh auto-update start
                    ↓
staging-update.sh: GitHub API → SHA of the last commit on the tracked branch
                    ↓
SHA changed and sha-<7> image on GHCR? → docker compose pull + up -d
                    ↓
container restarted 🚀
```

The tracked branch is `develop`, or `TRACK_BRANCH` from `.env` during the BHS cycle
(`release/x.y.z`). The clone's branch and `TRACK_BRANCH` always move together through
`ops.sh track`: the scripts and the compose file come from the clone, the image from
`TRACK_BRANCH`. `auto-update status` warns when they differ.

## Prerequisites

- Docker and Docker Compose, `git`, `curl`, `jq` (`sudo apt install jq`) and `flock`
  (package `util-linux`); without `flock` nothing is deployed
- `docker login ghcr.io` with a token with the `read:packages` scope (create it at
  https://github.com/settings/tokens/new?scopes=read:packages)
- The user that runs the timer needs, granted once by an administrator:
  - membership in the **`docker` group** (`usermod -aG docker <user>`, then log in again):
    `setup` and `migrate` refuse to run without access to the Docker daemon;
  - **linger** (`loginctl enable-linger <user>`), so the timer keeps running after logout:
    `setup` warns when it is off.

  `ops.sh` never calls `sudo`; if something must run as root, run that command (or
  `ops.sh` itself) as root.

  A session opened with `su` has no `XDG_RUNTIME_DIR`; `ops.sh` then uses
  `/run/user/<uid>` by itself. When that does not exist either (no linger, no login),
  `setup` and `migrate` stop and say so.

## First install

```bash
git clone https://github.com/A11yDevs/acessilia.git
cd acessilia
cp .env.example .env              # fill in the credentials (AI, Telegram, SMTP...)
./scripts/ops.sh auto-update setup
```

`setup` sets `COMPOSE_PROJECT_NAME=acessilia-staging` in `.env`, so the containers belong
to the same compose project whatever the clone's directory is called, then starts the stack
and enables `acessilia-staging-update.timer`.

## Migrating from `/opt/acessilia/staging`

Installs made by the former `setup-homologacao.sh` copied the scripts to
`/opt/acessilia/scripts` and kept `.env` and `var/` in `/opt/acessilia/staging`. To move
one into a clone:

```bash
git clone -b release/0.2.0 https://github.com/A11yDevs/acessilia.git ~/acessilia
cd ~/acessilia
./scripts/ops.sh auto-update migrate /opt/acessilia/staging
```

`migrate` first checks everything it needs: that it can read the old `.env` and all of
`var/` (it lists what it cannot read), that the clone has no different `.env`, that the
branch in `TRACK_BRANCH` can be checked out, and that Docker and the user's systemd instance
are reachable. Any failure stops it before anything changes, and a run interrupted later can
simply be repeated. It then disables the old `staging-update` timer (stopping if it cannot),
copies `.env` and `var/` (stopping the container meanwhile), moves staging to its own compose
project `acessilia-staging` — replacing the old container, whose data is now in `./var` —
checks out the branch in `TRACK_BRANCH` and runs `setup`. The old installs kept Acessilia
and the Toolbox in one project named `staging`; leaving it means a `--remove-orphans` here
can no longer delete the Toolbox's containers. `/opt/acessilia/staging` is left
untouched; remove it once staging works.

## Updating the scripts

`ops.sh track` without a branch runs `git pull` on the branch already tracked and updates:

```bash
./scripts/ops.sh track
```

`track` refuses to run when tracked files in the clone have local changes, so the server
never drifts from the repository.

## Management

```bash
./scripts/ops.sh auto-update status          # overview
./scripts/ops.sh auto-update check           # pass/fail verdict on the timer and its runs
./scripts/ops.sh auto-update start           # update now
./scripts/ops.sh auto-update recreate        # apply a change to .env
journalctl --user -u acessilia-staging-update.service -n 50 --no-pager
systemctl --user stop acessilia-staging-update.timer     # pause updates
systemctl --user start acessilia-staging-update.timer    # resume them
```

To test a locally built image, stop the timer first: otherwise the next update pulls the
GHCR image over it.

## Readiness alerting

`auto-update check` also probes `GET /api/v1/ready`, which checks every Toolbox provider the extraction chain needs and the one that exports TXT and HTML (`docstruct-export`, mandatory in every job: update the Toolbox before the core), plus that endpoint's artifact storage, where every delivered file is downloaded from. A failed probe is a problem, so the command exits 1. Point an existing monitor or a small cron/systemd timer at it, for example:

```bash
cd /path/to/acessilia
./scripts/ops.sh auto-update check >/var/log/acessilia-readiness.log 2>&1 \
  || logger -t acessilia "staging is not ready; see /var/log/acessilia-readiness.log"
```

A monitor that should only watch readiness can use `curl -fsS http://localhost:8000/api/v1/ready` instead; the endpoint returns 503 when a chain provider is unhealthy. The check allows 30 s for `/ready` because the route probes providers sequentially (3 s each) and may fail over between Toolbox endpoints; a 5 s limit would alert while the application was still ready. Raise `OPS_READY_TIMEOUT` when the deployment has more endpoints than that budget covers.

To test the alert with the homologation `FUSION_MODE=dual`, stop the MinerU service of a test instance's Toolbox and run the command: it must report `readiness endpoint does not answer or reports unavailable` and exit 1. Start the service again afterwards. Stopping Docling exercises the primary provider, which is checked in either mode, the same way. An invalid provider id does not work for this test: the application refuses to start with one.

## Processing limits and fusion mode

The effective `MAX_PAGES` and `FUSION_MODE` are the values inside the running container, not the `.env.example` defaults. `auto-update status` prints both; record them with the install:

```bash
docker exec acessilia-staging printenv MAX_PAGES FUSION_MODE
```

### Changing a limit

The container reads `.env` only when it is created (`env_file` in `docker-compose.staging.yml`), so `docker restart` keeps the old values. Edit `.env` in the clone and recreate the container:

```bash
cd /path/to/acessilia                 # the clone: docker-compose.staging.yml and .env
cp .env ".env.bak-$(date +%F)"
sed -i 's/^MAX_PAGES=.*/MAX_PAGES=50/' .env
grep -q '^FUSION_MODE=' .env && sed -i 's/^FUSION_MODE=.*/FUSION_MODE=dual/' .env \
  || echo 'FUSION_MODE=dual' >> .env
grep -nE '^(MAX_PAGES|FUSION_MODE|FUSION_SECONDARY_PROVIDER)=' .env   # one line each
./scripts/ops.sh auto-update recreate
docker exec acessilia-staging printenv MAX_PAGES FUSION_MODE
./scripts/ops.sh auto-update check
```

Run it from the clone: `.env` sets `COMPOSE_PROJECT_NAME` (`acessilia-staging` on a fresh install; a migrated one may keep its former name, which `auto-update check` shows), and compose reads it only from the project directory. When a variable appears twice in `.env`, the last line wins. Use `recreate` rather than a manual `docker compose up`: it waits for a running update, and the timer skips its run meanwhile. It starts the local image of the tracked branch and never pulls: when that image is not on the machine it stops and says so. Recreating the container interrupts the running job, which resumes from its last checkpoint; wait for the queue to drain when you can. The update timer runs `docker compose up -d` with the same `.env`, so it keeps the change.

- **Preflight decision:** the early check rejects only a PDF whose count comes from `pymupdf` (`page_count_source == "pymupdf"`). Without a trustworthy count — a failed inspection, a content-stream scan, a non-PDF — rejecting before extraction would refuse legitimate scanned documents, so the limit stays authoritative after extraction (`_check_page_limit` in `libs/core/src/acessilia_core/pipeline/preflight.py`). No separate page cap is added for dual extraction: the same limit applies to the extracted manifest and the provider timeouts bound remote work.
- **Page limit decision:** homologation uses `MAX_PAGES=50`, the `.env.example` default. On 2026-11-18 the container had `MAX_PAGES=2000`. A document that large passes the early check and, in dual mode, holds both providers until the extraction deadline (`TOOLBOX_EXTRACTION_TIMEOUT_SECONDS`, 1500 s): the failure of 30/10, with 201 pages. Raise the limit only after measuring, in dual mode, how many pages an extraction completes within the deadline with margin.
- **Fusion mode decision:** homologation uses `FUSION_MODE=dual` (2026-11-18, replacing `single`). Quality through adjudication between the two providers is a research hypothesis under evaluation, so staging runs the fusion. `/ready` then depends on MinerU as well: a MinerU outage fails readiness and the alert above fires. Jobs keep running, because an extraction whose secondary fails degrades to the primary (`fusion.status = "degraded"`) and loses the adjudication of that document only; a secondary that hangs degrades the same way once the primary is complete (#603). Monitor both providers. This is a decision for the staging environment, not a product default.

## What the updater does with a container that is not running

Every run reads the containers of the service before it looks at the commit, so an unchanged commit never hides a stopped container. `auto-update check` reads the same states.

| State | What the run does |
|-------|-------------------|
| The new container was left with a temporary name (`<id>_acessilia-staging`) | Renames it. One that already runs is kept as it is; one that never started is started |
| The new container has its name but never started | Starts it, at every run until it works |
| The old container stopped and its replacement never started | Removes the replacement and recreates the container from the local image |
| The container was stopped or removed by someone, or it keeps restarting | Changes nothing and fails. A new commit still deploys and starts it: to keep it stopped, disable the timer |
| Two or more candidates, or the name belongs to another project | Changes nothing and fails, with a new commit too |

A failed run ends with status 1 and leaves `running_sha` empty in `staging-status.json`.

## Troubleshooting

| Symptom | Cause | Fix |
|---------|-------|-----|
| `pull access denied` | GHCR token expired | `echo <token> \| docker login ghcr.io -u <user> --password-stdin` |
| `jq: command not found` | `jq` is not installed | `sudo apt install jq` |
| Docker gives `permission denied` | User is outside the `docker` group | log out and back in after `setup` |
| Timer doesn't run after logout | Linger is disabled | `sudo loginctl enable-linger $USER` |
| `image sha-xxxxxxx not yet published` | CI is still building the commit | wait for the next check |
| API fails (fallback enabled) | GitHub API unavailable | the script falls back to a direct `docker pull` |
| `acessilia-staging belongs to compose project '…' (dir)` | Another install owns the container | `./scripts/ops.sh auto-update migrate <dir>` |
| `acessilia-staging is named <id>_acessilia-staging` | A recreation was interrupted before Compose renamed the new container | wait for the next timer run, or `./scripts/ops.sh auto-update start` |
| `acessilia-staging is not running (exited)` | Someone stopped the container | `./scripts/ops.sh auto-update recreate` |
| `more than one container could be acessilia-staging` | More than one interrupted recreation | compare them with `docker ps -a --filter name=acessilia-staging`, keep the one that serves the jobs, then `./scripts/ops.sh auto-update start` |
| `flock not found` | `util-linux` is not installed | `sudo apt install util-linux` |
