# Changelog

All notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses [Semantic Versioning](https://semver.org/).

## [0.1.0] - 2026-12-04

### Added

- Collectors for Docker Compose, crontab, systemd timers, n8n workflow exports and the Power Platform inventory, plus hand-written annotations in `witnessmap.yaml`.
- Verifier that follows each job's command into shell scripts and Python imports and checks declared relations against the code, with `file:line` evidence and kind proof.
- Trust levels on every relation (`config`, `code`, `attested`, `declared`); unproven relations are drawn dashed.
- Drift report, accepted drift with reasons, invariants, a secrets gate and a schema check; a rejected model never replaces the published one.
- LikeC4 output with generated views, `witnessmap site` (static, served or single-file) and `witnessmap mcp`.
- Examples: Acorn Lab (fictional homelab) and Example Co (fictional Power Platform tenant).
