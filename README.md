<p align="center">
  <a href="https://alexguardiola.github.io/witnessmap/"><img src="docs/img/banner.svg" alt="Witnessmap: a pixel-art owl watches a small map draw itself. One arrow is seen in code, one is declared only, and one that claims writes turns out to read: kind contradicted." width="100%"></a>
</p>

<h3 align="center">A C4 map of your services and automations, generated from what is really there, where every arrow carries its proof.</h3>

<p align="center">
  <img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-blue?style=flat-square">
  <img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-555?style=flat-square">
  <img alt="LikeC4 1.61.1" src="https://img.shields.io/badge/LikeC4-1.61.1-555?style=flat-square">
  <a href="https://github.com/alexguardiola/witnessmap/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/alexguardiola/witnessmap/actions/workflows/ci.yml/badge.svg"></a>
</p>

<p align="center">
  <a href="https://alexguardiola.github.io/witnessmap/"><b>Live map</b></a> · <a href="#quick-start">Quick start</a> · <a href="#how-it-works">How it works</a> · <a href="#configuration">Configuration</a> · <a href="#power-platform">Power Platform</a> · <a href="#for-agents-mcp">For agents (MCP)</a> · <a href="#limitations">Limitations</a>
</p>

Architecture diagrams drift the day after you draw them, and a diagram that is wrong looks exactly like one that is right. Witnessmap builds the map from the files that already run your systems (Docker Compose, crontabs, systemd timers, n8n workflow exports, a Power Platform inventory) and says, for every relation, how it is known:

| | Meaning | Drawn |
|---|---|---|
| `config` | read from a configuration file or inventory | solid |
| `code` | a person declared it **and** it was found in the code the job runs, with `file:line` | solid |
| `attested` | a person stated it, with a reason, and no file shows it | dashed |
| `declared` | a person stated it and nothing confirms it | dashed |

When the code and the documentation disagree, you get **drift** instead of a pretty, wrong picture.

<p align="center">
  <img src="docs/img/view-jobs.png" alt="LikeC4 view of three scheduled jobs: backup reads the database and notifies Telegram, healthcheck reads the notes API, and weekly-report has a red arrow to the database labelled 'weekly counts (kind contradicted)'" width="100%">
</p>

<p align="center">
  Explore both examples live, built from this repository on every push: <a href="https://alexguardiola.github.io/witnessmap/">Acorn Lab</a> (a homelab) · <a href="https://alexguardiola.github.io/witnessmap/example-co/">Example Co</a> (Power Platform)
</p>

## Features

- **Generated, never drawn.** Collectors for Docker Compose, crontab, systemd timers, n8n workflow exports and the Power Platform inventory. Run it daily and the map follows the systems.
- **A verifier that reads the code.** For each scheduled job it follows the command into shell scripts and Python imports, finds the URLs, containers and webhook calls it really makes, and checks every declared relation against them. Evidence is quoted as `file:line` (`command:1` when it is the job's own command line), with secrets redacted.
- **Kind proof.** A job that says it *writes* a database but only runs `SELECT` is flagged `kind_contradicted`.
- **Honest failure.** Invariants (minimum counts, must-have relations, no sudden mass disappearance), a secrets gate and a schema check. A model that fails any of them is rejected and the last good map stays published.
- **A browsable site and an MCP server.** The output is a [LikeC4](https://likec4.dev) workspace: build a static site, or let an agent query the map through LikeC4's own MCP server.
- **Small.** Python 3.11+ and PyYAML. LikeC4 runs from its pinned Docker image, with no network and the map mounted read-only.

## Quick start

You need Python 3.11+ and, for the site and the MCP server, Docker.

```bash
git clone --branch v0.1.0 https://github.com/alexguardiola/witnessmap.git
cd witnessmap
python3 -m venv .venv && . .venv/bin/activate
pip install .

cd examples/acorn-lab           # a fictional homelab: compose, cron, a timer, scripts and n8n exports
witnessmap generate
```

```text
21 elements, 21 relations (19 facts: 14 config + 5 seen in code; 2 attested, 0 declared only)
2 open drift (run `witnessmap drift`)
```

Acorn Lab ships one job entry that was written from memory and is wrong on purpose:

```console
$ witnessmap drift
kind_contradicted  lab.jobs.weekly_report -> lab.db  (declared writes, the code shows reads)
touches_candidate  lab.jobs.weekly_report -> lab.n8n.weekly_digest  (scripts/weekly-report.sh:6: -d "{\"notes\": $count}" http://n8n:5678/webhook/…)

$ witnessmap explain lab.jobs.backup
lab.jobs.backup  [job]  backup
  Nightly dump of the notes database, then a message to the owner

out:
  code    reads    -> lab.db  pg_dump kind:matched
           scripts/backup.sh:5: docker exec db pg_dump -U notes notes > "/srv/backups/notes-$stamp.sql"
  code    notifies -> telegram  backup done kind:matched
           tools/notify.py:11: request = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=body,
```

The webhook path in the drift line is replaced with `…`: paths, query strings and tokens never reach the map.

Browse it:

```bash
witnessmap site --serve           # http://localhost:5173
witnessmap site                   # static site in out/site
witnessmap site --single-file     # one self-contained HTML file in out/site-single
```

Start your own with `witnessmap init`, which writes a `witnessmap.yaml` and the `spec.c4` you can restyle.

## How it works

```mermaid
flowchart LR
  A[Compose, crontab,<br/>systemd, n8n exports,<br/>Power Platform inventory] --> B[Collectors]
  C[witnessmap.yaml<br/>what people know] --> B
  B --> D[Verifier<br/>reads the code jobs run]
  D --> E[model.json]
  E --> F{Schema, invariants,<br/>secrets gate}
  F -- pass --> G[LikeC4 workspace<br/>site + MCP]
  F -- fail --> H[rejected.json<br/>last good map kept]
```

1. **Collect.** Each source fills one graph. A source that fails is recorded as failed and never aborts the others; anything that cannot be placed becomes drift instead of disappearing.
2. **Resolve.** URLs, service names and container names become elements through an `endpoints` table, the Compose service names and the domains of your externals. Only `host:port` is kept, never the path.
3. **Verify.** For every job: parse the command (cron line or `ExecStart`), map runtime paths to your local copy (`path_map`), follow shell scripts and Python imports (up to 60 files), and collect evidence: URLs, `docker exec|restart|cp …` targets, n8n webhook calls matched to the exact workflow, and your own `hints`. Comments and `witnessmap: off` regions are ignored.
4. **Judge.** A declared relation with evidence becomes `code`; without evidence it stays `declared` (or `attested`, if you gave a reason) and is reported. Evidence for something you did not declare becomes a `touches_candidate`. The evidence lines also prove the **kind**: writes, reads, notifies or model calls.
5. **Check and publish.** `model.json` must match its schema, pass your invariants and contain none of the values in `--secrets-file`. Then the LikeC4 files are written.

<details>
<summary><b>Drift kinds</b></summary>

| Kind | What it means |
|---|---|
| `touches_unverified` | a declared relation that the job's code does not show |
| `touches_candidate` | the code reaches something the config does not declare |
| `kind_contradicted` | the code shows a different kind (declared *writes*, code only reads) |
| `attest_now_proven` | an attested relation is now visible in code: you can drop the `attest` |
| `touches_ignore_stale`, `missing_reason` | an ignore that matches nothing, or has no reason |
| `job_without_touches` | a job nobody documented (use `touches: []` for "touches nothing") |
| `job_code_not_found` | the command reaches no readable file; check `path_map` |
| `job_config_unmatched` | `witnessmap.yaml` describes a job no source found |
| `timer_without_service`, `unparsed_cron_line` | a systemd timer whose service is missing, or a crontab line that could not be read |
| `unresolved_url`, `unresolved_env_url` | a host no element owns; add it to `endpoints` or `externals` |
| `unresolved_depends_on`, `unparsed_compose_service` | a Compose `depends_on` to an unknown service, or a service that could not be read |
| `unresolved_workflow`, `duplicate_webhook_path` | an n8n sub-workflow call to an unknown workflow, or two workflows on the same webhook path |
| `connector_methods_unknown` | a Power Platform operation the connector catalog does not describe |
| `connector_operations_not_reported` | a connector listed with no operations (documented for tabular connectors) |
| `inventory_truncated`, `unknown_resource_type`, `resource_without_environment` | an incomplete or unexpected Power Platform export |
| `relation_to_unknown_element`, `relation_parent_child` | a relation that cannot be drawn: an unknown end, or a parent linked to its own child |
| `accepted_drift_stale`, `accepted_without_reason` | an accepted entry that matches nothing, or has no reason |

Accept drift you understand, with a reason: `accepted_drift: [{kind, item, reason}]`. `witnessmap drift --all` shows accepted entries too.
</details>

<details>
<summary><b>Exit codes</b> (for cron, CI and timers)</summary>

| Code | `generate` |
|---|---|
| 0 | published |
| 1 | published, open drift, and `--strict` was given (`witnessmap drift --strict` does the same on an existing map) |
| 2 | published, but a source failed and your invariants allow it |
| 3 | rejected: schema, invariant or secrets gate; the previous `model.json` is untouched |
| 64 | usage or configuration error |
</details>

## Configuration

Every path is relative to `witnessmap.yaml`. The full annotated format is in [`witnessmap/config.py`](witnessmap/config.py); the [Acorn Lab config](examples/acorn-lab/witnessmap.yaml) uses most of it.

```yaml
project: acorn-lab
hosts:
  lab:
    compose: docker-compose.yml
    crontab: crontab.txt            # `crontab -l > crontab.txt`
    systemd: systemd/               # copies of your .timer and .service units
    path_map: {/opt/acorn: .}       # the jobs run /opt/acorn/...; the same code lives here
n8n:
  service: lab.n8n
  exports: n8n/*.json               # `n8n export:workflow --all --output=...` or the editor's download
externals:
  telegram: {title: Telegram, domains: [api.telegram.org]}
jobs:
  lab.jobs.backup:
    area: backups                   # one view per area
    touches:
      - {to: lab.db, kind: reads}
      - {to: telegram, kind: notifies}
invariants:
  min_counts: {job: 3}
  must_have: [{from: lab.jobs.backup, to: lab.db}]
  max_drop_pct: 30
```

Relations you add by hand can only be `attested` (with a `reason`) or `declared`: facts come from sources.

## Power Platform

Witnessmap reads the [Power Platform inventory](https://learn.microsoft.com/power-platform/admin/inventory-schema): environments, cloud flows, agent flows, apps and Copilot Studio agents, and the connectors and operations each one uses. The connector catalog in the same inventory gives every operation's HTTP method, so a flow that only `GET`s from SharePoint *reads* it, and one that `POST`s *writes* it. The flow's trigger becomes an arrow from its connector.

<p align="center">
  <img src="docs/img/view-power-platform.png" alt="LikeC4 view of a Finance environment: three cloud flows with red write arrows and blue read arrows to individual connectors such as SharePoint, Approvals, Teams, SQL Server and Dataverse" width="100%">
</p>

[`examples/example-co`](examples/example-co) is a fictional company in that format. To map yours, export the inventory pages with the [inventory API](https://learn.microsoft.com/power-platform/admin/inventory-api) (`POST {PowerPlatformAPI}/resourcequery/resources/query?api-version=2024-10-01`, following `skipToken`) or the preview `pac resource-query query-resources` command, save each page as JSON, and point `powerplatform.inventory` at them. Export the `microsoft.powerplatformconnector/connectors` records to a file for `powerplatform.connectors`.

Owner, creator and modifier fields are never read. Environment, flow and app names are copied as written, so a resource named after a person puts that name in the map. Two limits come from the inventory itself: built-in actions (HTTP, control, data operations) are not listed, and tabular connectors bound as data sources report no operations. Environment groups and Power Pages sites are not mapped yet; they show up as `unknown_resource_type` drift.

## For agents (MCP)

`witnessmap mcp` runs LikeC4's MCP server on stdio over your generated map: 22 tools to search elements, follow relationships, compute what breaks when something is removed, and read views. Every relation carries its `verified`, `evidence` and `kind_proof` as metadata, so an agent can tell a fact from a guess.

```bash
claude mcp add witnessmap -- witnessmap mcp -o /path/to/out     # Claude Code
```

The workspace is mounted read-only and the container has no network, so the one tool that writes (`apply-semantic-layout`) cannot change your map.

## Measured numbers

On a desktop (Ryzen 7 7800X3D, Python 3.12): `witnessmap generate` takes about 0.05 s for each example, and `witnessmap site` about 2.5 s once the LikeC4 image is pulled. The test suite (160+ tests) runs in under a second. Measured on 2026-12-04.

## Limitations

- Not everything is a source yet: reverse-proxy configs (Caddyfile, nginx), Kubernetes, and n8n's AI/LangChain nodes are not read. State those relations as `attested` until a collector exists.
- The verifier follows shell and Python. A job written in another language needs `hints` or `verify_skip: <reason>`.
- Evidence is pattern matching, not execution: a URL built at runtime from pieces is invisible. That is why unproven relations stay dashed instead of being guessed.
- Crontab and systemd are read from files you copy, not from a live machine.

## Security notes

- Witnessmap only reads. It runs nothing from your jobs and needs no credentials.
- Evidence lines are redacted (credentials inside URLs, query strings, webhook paths, `Authorization` headers, `curl -u`, `auth=(…)`, `token=`/`password=`-style values including names like `DB_PASSWORD`, long random strings) and capped at 120 characters.
- `--secrets-file .env` blocks publishing if any value of 12+ characters from that file appears anywhere in the model. The report names the value by its position, never its content, and `rejected.json` holds only the reasons, not the model.
- n8n `credentials` blocks are skipped; Power Platform person fields are never read.
- LikeC4 runs from an image pinned by digest, with `--network none` for builds and the MCP server, and the workspace mounted read-only.

## Repository layout

```text
witnessmap/        the package: model, config, collectors/, verify, invariants, emit, cli, spec.c4
examples/          acorn-lab (fictional homelab) and example-co (fictional Power Platform tenant)
tests/             pytest suite with fictional fixtures
docs/art/          pixelart.py, which draws the owl, the banner and its animated SVG
```

## License

MIT. LikeC4 is MIT-licensed and runs from its official image. Docker, n8n, Microsoft Power Platform, Power Automate, Copilot Studio, Telegram and other product names are trademarks of their owners; this project is not affiliated with any of them. All names, hosts and data in the examples and tests are invented.
