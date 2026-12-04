# Changelog

All notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Fixed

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
