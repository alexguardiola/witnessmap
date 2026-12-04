#!/usr/bin/env bash
# Counts last week's notes and hands the numbers to the n8n digest workflow.
set -euo pipefail
count=$(docker exec db psql -U notes -tAc "SELECT count(*) FROM notes WHERE created > now() - interval '7 days'")
curl -fsS -X POST -H 'Content-Type: application/json' \
  -d "{\"notes\": $count}" http://n8n:5678/webhook/weekly-digest
