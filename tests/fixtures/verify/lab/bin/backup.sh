#!/bin/bash
# Nightly backup of the fictional lab. Everything here is invented.
# curl https://commented.example.test/old
pg_dump labdb > /tmp/labdb.sql
docker restart lab-cache
curl -s https://real.example.test/ping # https://trailing.example.test/x
echo "see helper bin/notify.sh"
bash tests/skip.sh
python3 -m tools.report
# witnessmap: off
curl https://hidden.example.test/skipme
# witnessmap: on
bash bin/hook.sh
