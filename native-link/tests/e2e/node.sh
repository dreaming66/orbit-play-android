#!/bin/sh
# Starts Orbit Link behind the simulated home router. SERVICES=1 also starts
# the stand-in PS5 services and an iperf3 server.
set -e
ip route replace default via "$GATEWAY"
if [ -n "${SERVICES:-}" ]; then
  python3 /tests/ps5_services.py &
  iperf3 -s -D -p 5201
fi
exec orbit-link-node --data /tmp/orbit-link --listen 0.0.0.0:34180 "$@"
