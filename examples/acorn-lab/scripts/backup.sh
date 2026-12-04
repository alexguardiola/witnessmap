#!/usr/bin/env bash
# Nightly dump of the notes database, then a short message to the owner.
set -euo pipefail
stamp=$(date +%F)
docker exec db pg_dump -U notes notes > "/srv/backups/notes-$stamp.sql"
python3 /opt/acorn/tools/notify.py "backup $stamp ok"
