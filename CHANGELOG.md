# Changelog

All notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.2.2] - 2026-12-06

### Added

- `witnessmap generate --confine DIR` reads no source outside `DIR`. A path, a glob or a symbolic link in the config that leads elsewhere fails that source with `PathOutsideRootError` and the model is rejected; a config file that is itself a link outside `DIR` is refused before it is read. The output is not written through a symbolic link placed inside `DIR` (`out/model.json` linked to a file elsewhere would have been overwritten); every link on the way to the output is checked as the system resolves it, and an output directory that cannot be listed is refused. Meant for a config someone else can change, as in CI.

### Changed

- The GitHub Action confines the run to the checkout by default. A config that reads files elsewhere on the runner now fails that source; set `confine: "false"` to get the old behaviour.

### Fixed

- A YAML file with nested aliases (the config, a Compose file, a Kubernetes manifest) no longer stalls the run: a document that expands to more than a million values is refused (`YamlTooLargeError`). Nine levels of nine aliases in a Compose `environment` took about 20 seconds before, and each further level nine times longer.
- Large sources no longer slow the run quadratically: adding a relation, a drift entry or a blind spot was a scan of all the earlier ones. A Compose service with 40,000 environment entries took 20 seconds and now takes about one.

## [0.2.1] - 2026-12-06

### Changed

- Job ids change for cron jobs run through a wrapper: `lab.jobs.run_checked_2` becomes `lab.jobs.dump_db`. A `jobs:` entry keyed by the old id shows up as `job_config_unmatched` drift until it is renamed.

### Fixed

- A cron job run through a wrapper (`wrapper label -- command`, `nice`, `timeout -s KILL 10`, `bash`, `sh -c '...'`) is named after the command it runs. Before, every job behind the same wrapper got the wrapper's name with a number.
- A file a collector already reads (the Compose file, the crontab, the Caddyfile, n8n exports, manifests, Terraform state) is no longer read as the code of a job that names it. A deploy script that mentions `docker-compose.yml` used to get a `touches_candidate` for every URL in the Compose environment.
- In a config file a job reads, a URL in a `description`, `title`, `summary`, `comment`, `notes`, `help`, `doc` or `about` value is text for people and no longer counts as a call.
- A rejected model names the error class of a failed source (`source n8n failed (ValueError)`). The message itself stays out: it may quote the file.
- An absolute glob in the config (`exports: /srv/n8n/*.json`) reads the files instead of failing the source.
- With `proxy:` set on a host, the other nginx, Caddy, Traefik or HAProxy services of that host are plain services, not proxies whose routes are missing. The `proxy_routes_unread` blind spot now says so.
- README: the redaction description no longer says that URL paths never reach the map. Evidence lines quote code; webhook paths, query strings and credentials are removed, other paths are not.

## [0.2.0] - 2026-12-04

### Added

- Coverage and blind spots: every run writes `coverage` and `blind_spots` into `model.json`, prints them, and `witnessmap coverage` shows them. New invariants `min_fact_pct`, `min_explained_pct` and `max_blind_spots`.
- Runtime evidence from saved exports (Jaeger dependencies, a Prometheus service-graph query, Hubble flows, a plain edge list). New trust level `observed`; new drift kinds `observed_unmodeled`, `observed_unresolved` and `relation_silent`.
- Job health from a Healthchecks check list or a plain run list, with a health view in the map.
- Collectors for Caddyfile, nginx and Traefik labels, Kubernetes manifests, and Terraform or OpenTofu `show -json` output.
- `report.html`, a self-contained report written by `generate` and copied into the site; `witnessmap report`.
- `witnessmap suggest` (what to change for each open drift entry, also as JSON) and `witnessmap export` (Mermaid).
- `witnessmap mcp --server witnessmap`: an MCP server over `model.json` with `impact`, `path`, `drift` and `coverage` (optional extra `witnessmap[mcp]`).
- A reusable GitHub Action (`action.yml`) and the Orchard Cloud example.
- Animated README banner (`docs/img/banner.svg`), drawn by `docs/art/pixelart.py` from the same layers as `banner.png`; it holds the final frame when the viewer prefers reduced motion.
- The examples published as live LikeC4 sites on GitHub Pages, rebuilt on every push to `main`.

### Changed

- `model.json` is now `schema_version` 2: relations have a `runtime` field and may be `observed`; `coverage` and `blind_spots` are new top-level keys. Anything that reads `model.json` and checks the version or the list of trust levels needs updating.
- `generate` prints two more lines (runtime and blind spots) and writes `report.html`.
- Acorn Lab now has four seeded findings instead of two, and its proxy routes come from a Caddyfile instead of an attested relation.

## [0.1.0] - 2026-12-04

### Added

- Collectors for Docker Compose, crontab, systemd timers, n8n workflow exports and the Power Platform inventory, plus hand-written annotations in `witnessmap.yaml`.
- Verifier that follows each job's command into shell scripts and Python imports and checks declared relations against the code, with `file:line` evidence and kind proof.
- Trust levels on every relation (`config`, `code`, `attested`, `declared`); unproven relations are drawn dashed.
- Drift report, accepted drift with reasons, invariants, a secrets gate and a schema check; a rejected model never replaces the published one.
- LikeC4 output with generated views, `witnessmap site` (static, served or single-file) and `witnessmap mcp`.
- Examples: Acorn Lab (fictional homelab) and Example Co (fictional Power Platform tenant).
