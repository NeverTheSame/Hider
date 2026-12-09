#!/bin/sh
# Public demo: the stand-in provider on loopback, the gateway in front of it.
# No --vault and no --log: the vault lives in memory only and is gone when the
# machine stops (fly.toml stops idle machines), and no decision log is written.
set -eu
python /app/deploy/fly/demo_upstream.py 8790 &
exec python -m hider proxy --listen 0.0.0.0:8080 --upstream http://127.0.0.1:8790
