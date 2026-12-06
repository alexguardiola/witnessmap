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
  <a href="https://alexguardiola.github.io/witnessmap/"><b>Live map</b></a> · <a href="#quick-start">Quick start</a> · <a href="#how-it-works">How it works</a> · <a href="#configuration">Configuration</a> · <a href="#coverage-and-blind-spots">Coverage</a> · <a href="#runtime-evidence">Runtime evidence</a> · <a href="#sources">Sources</a> · <a href="#for-agents-mcp">For agents (MCP)</a> · <a href="#run-it-unattended">Run it unattended</a> · <a href="#limitations">Limitations</a>
</p>

Architecture diagrams drift the day after you draw them, and a diagram that is wrong looks exactly like one that is right. Witnessmap builds the map from the files that already run your systems (Docker Compose, reverse-proxy configs, crontabs, systemd timers, n8n workflow exports, Kubernetes manifests, Terraform state, a Power Platform inventory), checks it against what was seen happening (traces, a service graph, network flows) and says, for every relation, how it is known:

| | Meaning | Drawn |
|---|---|---|
| `config` | read from a configuration file or inventory | solid |
| `code` | a person declared it **and** it was found in the code the job runs, with `file:line` | solid |
| `observed` | seen happening in a runtime export: traces, a service graph or network flows | solid |
| `attested` | a person stated it, with a reason, and no file shows it | dashed |
| `declared` | a person stated it and nothing confirms it | dashed |

When the code, the documentation and the traffic disagree, you get **drift** instead of a pretty, wrong picture. And every run reports its own **coverage and blind spots**: how much of the observed traffic the map explains, and what no source could see.

<p align="center">
  <img src="docs/img/view-jobs.png" alt="LikeC4 view of three scheduled jobs: backup reads the database and notifies Telegram, healthcheck reads the notes API, and weekly-report has a red arrow to the database labelled 'weekly counts (kind contradicted)'" width="100%">
</p>

<p align="center">
  Explore the examples live, built from this repository on every push: <a href="https://alexguardiola.github.io/witnessmap/">Acorn Lab</a> (a homelab) · <a href="https://alexguardiola.github.io/witnessmap/example-co/">Example Co</a> (Power Platform) · <a href="https://alexguardiola.github.io/witnessmap/orchard-cloud/">Orchard Cloud</a> (Kubernetes, Terraform and network flows). Each has its <a href="https://alexguardiola.github.io/witnessmap/report.html">report</a>.
</p>

## Features

- **Generated, never drawn.** Collectors for Docker Compose, Caddy, nginx and Traefik routes, crontab, systemd timers, n8n workflow exports, Kubernetes manifests, Terraform or OpenTofu state and the Power Platform inventory. Run it daily and the map follows the systems.
- **Checked against what happened.** Jaeger dependencies, a Prometheus service-graph query, Hubble flows or a plain edge list confirm relations, add traffic nobody documented and flag relations that stayed silent.
- **It says what it cannot see.** Coverage numbers and a list of blind spots in every run, in `model.json`, on the command line and on the report page.
- **A verifier that reads the code.** For each scheduled job it follows the command into shell scripts and Python imports, finds the URLs, containers and webhook calls it really makes, and checks every declared relation against them. Evidence is quoted as `file:line` (`command:1` when it is the job's own command line), with secrets redacted.
- **Kind proof.** A job that says it *writes* a database but only runs `SELECT` is flagged `kind_contradicted`.
- **Honest failure.** Invariants (minimum counts, must-have relations, no sudden mass disappearance), a secrets gate and a schema check. A model that fails any of them is rejected and the last good map stays published.
- **Honest failure, measured.** Invariants can also demand a minimum share of facts, a minimum share of explained traffic and a maximum number of blind spots.
- **A site, a report and two MCP servers.** The output is a [LikeC4](https://likec4.dev) workspace and a one-file HTML report. An agent can query the map through LikeC4's MCP server or through Witnessmap's own (`impact`, `drift`, `coverage`, `path`), which needs no Docker.
- **Deterministic first.** `witnessmap suggest` turns each open drift entry into the edit to make. A person or an agent applies it; the next run decides whether it was right.
- **Small.** Python 3.11+ and PyYAML. LikeC4 runs from its pinned Docker image, with no network and the map mounted read-only.

## Quick start

You need Python 3.11+ and, for the site and the MCP server, Docker.

```bash
git clone --branch v0.2.2 https://github.com/alexguardiola/witnessmap.git
cd witnessmap
python3 -m venv .venv && . .venv/bin/activate
pip install .

cd examples/acorn-lab           # a fictional homelab: compose, a Caddyfile, cron, a timer, scripts, n8n exports,
                                # a week of traces and the job run history
witnessmap generate
```

```text
21 elements, 23 relations (23 facts: 16 config + 5 seen in code + 2 observed at runtime; 0 attested, 0 declared only)
4 open drift (run `witnessmap drift`)
runtime: the map explains 11 of 12 observed edges (91.7%); 0 unresolved; 1 of 12 checkable relations silent
2 blind spots (run `witnessmap coverage`)
```

Acorn Lab ships one job entry that was written from memory and is wrong on purpose, one call nobody documented and one configured dependency that is never used:

```console
$ witnessmap drift
kind_contradicted   lab.jobs.weekly_report -> lab.db  (declared writes, the code shows reads)
observed_unmodeled  lab.uptime -> lab.notes_api  (672 calls seen by jaeger; no source or config explains them)
relation_silent     lab.notes_api -> lab.search  (not seen in 7 days, although other calls from lab.notes_api were)
touches_candidate   lab.jobs.weekly_report -> lab.n8n.weekly_digest  (scripts/weekly-report.sh:6: -d "{\"notes\": $count}" http://n8n:5678/webhook/…)

$ witnessmap suggest
kind_contradicted  lab.jobs.weekly_report -> lab.db
  evidence: declared writes, the code shows reads
  do: Change the kind of this touch to `reads`: that is what the code does.
    jobs:
      lab.jobs.weekly_report:
        touches:
          - {to: lab.db, kind: reads}
...

$ witnessmap explain lab.jobs.backup
lab.jobs.backup  [job]  backup
  Nightly dump of the notes database, then a message to the owner

out:
  code    reads    -> lab.db  pg_dump kind:matched
           scripts/backup.sh:5: docker exec db pg_dump -U notes notes > "/srv/backups/notes-$stamp.sql"
  code    notifies -> telegram  backup done kind:matched
           tools/notify.py:11: request = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=body,
```

The webhook path in the drift line is replaced with `…`. Evidence lines are quoted code with webhook paths, query strings and credentials removed; the rest of a URL path is quoted as written, so look at the output before you publish a map (see [Security notes](#security-notes)).

Browse it:

```bash
witnessmap site --serve           # http://localhost:5173
witnessmap site                   # static site in out/site
witnessmap site --single-file     # one self-contained HTML file in out/site-single
xdg-open out/report.html          # the report: coverage, blind spots, drift and health on one page
witnessmap export > map.mmd       # a Mermaid flowchart, for a README or a wiki
```

Start your own with `witnessmap init`, which writes a `witnessmap.yaml` and the `spec.c4` you can restyle.

## Coverage and blind spots

A map that hides its gaps is a promise. Every run measures itself and writes the result into `model.json`, the report and the terminal:

```console
$ witnessmap coverage
facts: 23 of 23 relations (100%): 16 config, 5 code, 2 observed; 0 attested, 0 declared
runtime: the map explains 11 of 12 observed edges (91.7%); 0 unresolved; 1 of 12 checkable relations silent
health: 2 up, 1 down
sources: 8 read

2 blind spots:
  calls_unknown        lab.search  (its own code is not read and nothing observed it: what it calls is unknown)
  not_seen_at_runtime  lab.search  (no runtime export mentions it, so its traffic is unknown)
```

<p align="center">
  <img src="docs/img/report.png" alt="The Witnessmap report for Acorn Lab: 100% of relations are facts, 91.7% of observed traffic is explained, 4 open drift, a bar showing how each relation is known and an orange panel listing two blind spots" width="80%">
</p>

Drift is something the run saw and could not place. A blind spot is something it could not see at all:

| Blind spot | What it means |
|---|---|
| `no_runtime_evidence` | no runtime export is configured, so every relation is a statement about files |
| `not_seen_at_runtime` | no runtime export mentions this service, datastore or proxy |
| `calls_unknown` | a service whose code is not read and that nothing observed making calls |
| `proxy_routes_unread` | a reverse proxy with no routes read from its configuration |
| `job_code_unread` | a job whose code could not be read, or was skipped with `verify_skip` |
| `resource_type_unmapped` | a resource type (a Kubernetes kind, a Power Platform type) with no collector |
| `runtime_names_unresolved` | observed traffic names something no element owns |
| `no_health_evidence` | there are jobs and no run history |
| `source_failed` | an input could not be read |

You can make the numbers a condition for publishing: `invariants: {min_fact_pct: 80, min_explained_pct: 70, max_blind_spots: 5}`.

## Runtime evidence

Configuration says what should happen. A runtime export says what did. Witnessmap reads saved exports, never a live system:

| Key | What to save | Format checked against |
|---|---|---|
| `jaeger` | the response of `GET /api/dependencies` on the Jaeger query service (what its dependency graph page loads) | Jaeger's `DependencyLink` (`parent`, `child`, `callCount`); the endpoint is internal to Jaeger and unversioned |
| `prometheus` | an instant or range query that returns one series per caller and callee, for example `increase(traces_service_graph_request_total[7d])` | Tempo service graphs (`client`, `server` labels); other metrics through `prometheus_labels` |
| `hubble` | `hubble observe --since 168h -o json` | Cilium's flow API (`source`, `destination`, `destination_names`, `verdict`, `is_reply`) |
| `edges` | your own list: JSON `[{from, to, count, last_seen}]` or CSV with those columns | this project's format, for anything else |

```yaml
runtime:
  jaeger: runtime/dependencies.json
  names: {ollama: gpu.ollama}     # a runtime name no file knows -> element id
  ignore: ["otel-*"]              # names that are not part of the system
  window: 7 days                  # what the export covers; used in messages
```

For each observed edge between two known elements:

- a relation already on the map gets a `runtime` record (count, last seen). If it was only a claim (`attested`, `declared`), it becomes `observed`: a fact;
- traffic no relation explains is added to the map as `observed` and reported as `observed_unmodeled`;
- a name no element owns is reported as `observed_unresolved`.

And in the other direction: a relation whose caller does appear in the export making other calls, and which was not seen, is reported as `relation_silent`. A caller that never appears in the export is never called silent, because nothing can be said about it.

Runtime evidence is as fine as the export. When a trace says `n8n` called Telegram, that traffic is explained by the workflows that notify Telegram, and none of them is called silent; but it proves no workflow in particular, so each keeps its own trust level. Only an edge at least as specific as the relation turns a claim into `observed`.

`explained_pct` counts edges between two known elements. Edges that name something unknown are counted apart, as unresolved.

## Health

`health.healthchecks` reads a saved [Healthchecks](https://healthchecks.io/docs/api/) check list (`GET /api/v3/checks/`); `health.runs` reads a plain `[{job, last_run, ok}]` list and compares it with each job's `expect: 1d`. Every job gets `up`, `late`, `down`, `never` or `unknown`; the map has a health view and the report lists what is down. Only the status and a date are read: ping URLs are never touched.

## How it works

```mermaid
flowchart LR
  A[Compose, proxies, crontab,<br/>systemd, n8n, Kubernetes,<br/>Terraform, Power Platform] --> B[Collectors]
  C[witnessmap.yaml<br/>what people know] --> B
  B --> D[Verifier<br/>reads the code jobs run]
  R[Runtime exports<br/>and run history] --> O[Observed traffic<br/>and job health]
  D --> O
  O --> E[model.json<br/>+ coverage and blind spots]
  E --> F{Schema, invariants,<br/>secrets gate}
  F -- pass --> G[LikeC4 workspace,<br/>report, site + MCP]
  F -- fail --> H[rejected.json<br/>last good map kept]
```

1. **Collect.** Each source fills one graph. A source that fails is recorded as failed and never aborts the others; anything that cannot be placed becomes drift instead of disappearing.
2. **Resolve.** URLs, service names and container names become elements through an `endpoints` table, the Compose service names and the domains of your externals. For the element a URL resolves to, and for drift about hosts nobody owns, only `host:port` is kept, never the path.
3. **Verify.** For every job: parse the command (cron line or `ExecStart`), map runtime paths to your local copy (`path_map`), follow shell scripts and Python imports (up to 60 files), and collect evidence: URLs, `docker exec|restart|cp …` targets, n8n webhook calls matched to the exact workflow, and your own `hints`. Comments and `witnessmap: off` regions are ignored.
4. **Judge.** A declared relation with evidence becomes `code`; without evidence it stays `declared` (or `attested`, if you gave a reason) and is reported. Evidence for something you did not declare becomes a `touches_candidate`. The evidence lines also prove the **kind**: writes, reads, notifies or model calls.
5. **Observe.** Runtime exports confirm relations, add the traffic nobody documented and name the relations that stayed silent; run history sets each job's health.
6. **Measure.** Coverage and blind spots are computed from what is about to be published.
7. **Check and publish.** `model.json` must match its schema, pass your invariants and contain none of the values in `--secrets-file`. Then the LikeC4 files and `report.html` are written.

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
| `observed_unmodeled`, `observed_unresolved` | traffic seen at runtime that no relation explains, or that names something no element owns |
| `relation_silent` | a relation whose caller is instrumented and that was not seen in the export window |
| `unresolved_upstream`, `dynamic_upstream`, `unparsed_proxy_block` | a proxy route to a host no element owns, an upstream decided at runtime, or a block that could not be read |
| `service_without_workload`, `unresolved_backend`, `unresolved_external_name`, `unknown_manifest_kind`, `unparsed_manifest` | Kubernetes objects that point at nothing known, kinds with no collector, or documents that are not manifests |
| `unresolved_terraform_reference`, `unknown_terraform_mode`, `malformed_terraform_entry` | a Terraform reference to a resource that is not in the file, or an entry that could not be read |
| `health_check_unmatched` | a check in the run history that no job has |
| `relation_to_unknown_element`, `relation_parent_child` | a relation that cannot be drawn: an unknown end, or a parent linked to its own child |
| `accepted_drift_stale`, `accepted_without_reason` | an accepted entry that matches nothing, or has no reason |

Accept drift you understand, with a reason: `accepted_drift: [{kind, item, reason}]`. `witnessmap drift --all` shows accepted entries too, and `witnessmap suggest` says what to change for each open one.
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
    compose: docker-compose.yml     # Traefik labels are read from here too
    caddyfile: Caddyfile            # or nginx: nginx.conf (a file, or a directory of *.conf)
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

## Sources

| Source | Config | What becomes of it |
|---|---|---|
| Docker Compose | `hosts.<h>.compose` | services, `depends_on`, URLs in `environment` |
| Caddy, nginx | `hosts.<h>.caddyfile`, `hosts.<h>.nginx` | one `routes` relation per site and upstream, with `file:line` |
| Traefik | labels in the Compose file | one `routes` relation per router |
| crontab, systemd | `hosts.<h>.crontab`, `hosts.<h>.systemd` | jobs, verified against the code they run |
| n8n | `n8n.exports` | workflows, their HTTP calls, sub-workflows and webhooks |
| Kubernetes | `kubernetes.manifests` | workloads, CronJobs, Ingress and HTTPRoute routes, URLs and hosts in `env` and ConfigMaps. Service names resolve to the workload behind them. Secrets are never read |
| Terraform, OpenTofu | `terraform.state` (`show -json`, state or plan) | resources, `depends_on` and references. Hostnames a resource exposes resolve URLs found elsewhere, so a Kubernetes `DATABASE_HOST` lands on the Terraform database. No other value is copied |
| Power Platform | `powerplatform.inventory` | environments, flows, apps, agents and the connectors they use |
| Runtime, health | `runtime.*`, `health.*` | see above |

[`examples/orchard-cloud`](examples/orchard-cloud) joins Kubernetes manifests, a Terraform state and a week of Hubble flows in one map.

## Power Platform

Witnessmap reads the [Power Platform inventory](https://learn.microsoft.com/power-platform/admin/inventory-schema): environments, cloud flows, agent flows, apps and Copilot Studio agents, and the connectors and operations each one uses. The connector catalog in the same inventory gives every operation's HTTP method, so a flow that only `GET`s from SharePoint *reads* it, and one that `POST`s *writes* it. The flow's trigger becomes an arrow from its connector.

<p align="center">
  <img src="docs/img/view-power-platform.png" alt="LikeC4 view of a Finance environment: three cloud flows with red write arrows and blue read arrows to individual connectors such as SharePoint, Approvals, Teams, SQL Server and Dataverse" width="100%">
</p>

[`examples/example-co`](examples/example-co) is a fictional company in that format. To map yours, export the inventory pages with the [inventory API](https://learn.microsoft.com/power-platform/admin/inventory-api) (`POST {PowerPlatformAPI}/resourcequery/resources/query?api-version=2024-10-01`, following `skipToken`) or the preview `pac resource-query query-resources` command, save each page as JSON, and point `powerplatform.inventory` at them. Export the `microsoft.powerplatformconnector/connectors` records to a file for `powerplatform.connectors`.

Owner, creator and modifier fields are never read. Environment, flow and app names are copied as written, so a resource named after a person puts that name in the map. Two limits come from the inventory itself: built-in actions (HTTP, control, data operations) are not listed, and tabular connectors bound as data sources report no operations. Environment groups and Power Pages sites are not mapped yet; they show up as `unknown_resource_type` drift.

## For agents (MCP)

Two servers, both read-only, both on stdio:

```bash
pip install 'witnessmap[mcp]'
claude mcp add witnessmap -- witnessmap mcp --server witnessmap -o /path/to/out   # Witnessmap's own tools, no Docker
claude mcp add witnessmap-c4 -- witnessmap mcp -o /path/to/out                    # LikeC4's tools, needs Docker
```

`--server witnessmap` answers from `model.json`: `overview`, `search`, `element`, `impact` (who is affected if this stops, by distance, with the weakest trust level on each path), `path`, `drift` and `coverage` (the numbers and the blind spots). The model is read again on every call, and a map older than 48 hours answers with a warning.

Without `--server`, `witnessmap mcp` runs LikeC4's MCP server over the generated workspace: 22 tools to search elements, follow relationships and read views. Every relation carries its `verified`, `evidence` and `kind_proof` as metadata. The workspace is mounted read-only and the container has no network, so the one tool that writes (`apply-semantic-layout`) cannot change your map.

Either way an agent can tell a fact from a guess, and what it reads is data taken from your files: treat it as such.

## Run it unattended

A cron line or a systemd timer is enough: `witnessmap generate --strict --secrets-file .env && witnessmap site`. The exit code says what happened, and a rejected model never replaces the published one.

On GitHub, this repository is also an action. It generates the map, writes the numbers to the job summary, builds the site and can keep one issue up to date with the open drift and the edit each entry needs:

```yaml
- uses: alexguardiola/witnessmap@<commit>
  with:
    config: witnessmap.yaml
    drift-issue: "true"
    github-token: ${{ github.token }}
```

[`docs/action.md`](docs/action.md) has a full workflow and the pattern for letting an agent propose the fixes: the agent applies what `witnessmap suggest --json` marks as exact on a branch, the action with `strict: "true"` judges the pull request, a person merges.

## Measured numbers

On a desktop (Ryzen 7 7800X3D, Python 3.12): `witnessmap generate` takes about 0.05 s for each example, and `witnessmap site` about 2.5 s once the LikeC4 image is pulled. The test suite (400+ tests) runs in about 2.5 seconds. Measured on 2026-12-04.

## What has been checked, and how

- The three examples generate, LikeC4 1.61.1 validates them with no warnings and builds their sites, in CI on every push.
- The MCP server was exercised over stdio with the official Python SDK 2.3.0 (`initialize`, `tools/list`, `tools/call`).
- The input formats were written from their documentation or source (Jaeger's `DependencyLink`, Tempo service-graph labels, Cilium's flow API, Terraform's JSON output format, the Kubernetes API, Caddy, nginx and Traefik docs) and are tested with hand-written fixtures. They have not been run against a live Jaeger, Prometheus, Hubble, cluster or Terraform state by this project. If a real export is read wrong, that is a bug: please open an issue with a redacted sample.
- The GitHub Action runs in this repository's CI against the Acorn Lab example. Its drift-issue step has not been exercised yet.

## Limitations

- Not everything is a source yet: Helm charts and Kustomize overlays must be rendered first, cloud load balancer targets, service meshes' own configuration and n8n's AI/LangChain nodes are not read. State those relations as `attested` until a collector exists; the blind spots list tells you where.
- Runtime evidence only covers what the export covers. A service that is not instrumented is listed as a blind spot, not assumed quiet, and a call inside one service is invisible to a service graph.
- The code inside your containers is not read: only jobs are followed into their scripts. What a service calls comes from its configuration and from runtime evidence.
- The verifier follows shell and Python. A job written in another language needs `hints` or `verify_skip: <reason>`.
- Evidence is pattern matching, not execution: a URL built at runtime from pieces is invisible. That is why unproven relations stay dashed instead of being guessed.
- Everything is read from files you save, not from a live machine. Keeping those files fresh is your schedule's job.

## Security notes

- Witnessmap only reads. It runs nothing from your jobs and needs no credentials.
- Evidence lines are redacted (credentials inside URLs, query strings, webhook paths, `Authorization` headers, `curl -u`, `auth=(…)`, `token=`/`password=`-style values including names like `DB_PASSWORD`, long random strings) and capped at 120 characters.
- Redaction is pattern matching, not a guarantee. A URL path that is itself a secret and shorter than 32 characters (a reset link, a short token in the path) is quoted as written. Pass `--secrets-file` and read the evidence before publishing a map outside your team.
- `--secrets-file .env` blocks publishing if any value of 12+ characters from that file appears anywhere in the model. The report names the value by its position, never its content, and `rejected.json` holds only the reasons, not the model.
- n8n `credentials` blocks are skipped; Power Platform person fields are never read; Kubernetes Secrets and `secretKeyRef` values are never read; from a Terraform state only resource addresses, types and the hostnames resources expose are used, and keys marked sensitive are skipped; Healthchecks ping URLs are never read.
- From a runtime export only two names, a count and a date are kept. Names that are not plain host-like tokens are not printed.
- `generate --confine DIR` reads no source outside `DIR`: a path, a glob or a symbolic link in the config that leads elsewhere fails that source (`PathOutsideRootError`) and the model is rejected, a config file that is itself a link outside `DIR` is refused, and the output is never written through a symbolic link placed inside `DIR`. Use it when someone else can change the config, as in CI; the GitHub Action confines to the checkout by default. Without the option the config may name any file you can read.
- A YAML document (the config, a Compose file, one document of a Kubernetes manifest) that expands to more than a million values through nested aliases is refused instead of read.
- `report.html` makes no network request and escapes everything it takes from the model.
- LikeC4 runs from an image pinned by digest, with `--network none` for builds and the MCP server, and the workspace mounted read-only.

## Repository layout

```text
witnessmap/        the package: model, config, collectors/, verify, runtime, health, coverage, invariants,
                   emit, report, suggest, export, query, mcpserver, cli, spec.c4
examples/          acorn-lab (homelab), example-co (Power Platform tenant), orchard-cloud (Kubernetes + Terraform)
action.yml         the GitHub Action; docs/action.md explains it
tests/             pytest suite with fictional fixtures
docs/art/          pixelart.py, which draws the owl, the banner and its animated SVG
```

## License

MIT. LikeC4 is MIT-licensed and runs from its official image. Docker, n8n, Kubernetes, Terraform, OpenTofu, Jaeger, Prometheus, Grafana Tempo, Cilium, Hubble, Caddy, nginx, Traefik, Healthchecks, Microsoft Power Platform, Power Automate, Copilot Studio, Telegram and other product names are trademarks of their owners; this project is not affiliated with any of them. All names, hosts and data in the examples and tests are invented.
