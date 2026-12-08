#!/usr/bin/env bash
# Runs the end-to-end test in Docker. Needs nothing but Docker; no console.
#   KEEP=1 ./run.sh    leave the containers running afterwards
set -uo pipefail
cd "$(dirname "$0")"
mkdir -p .out
dc() { docker compose "$@"; }
driver() { echo; echo "=== $*"; dc exec -T control python3 /tests/driver.py "$@" || status=1; }
block() { dc exec -T router1 sh /tests/router.sh block 11.77.0.22; dc exec -T router2 sh /tests/router.sh block 11.77.0.21; }
unblock() { dc exec -T router1 sh /tests/router.sh unblock 11.77.0.22; dc exec -T router2 sh /tests/router.sh unblock 11.77.0.21; }
cleanup() {
  dc logs --no-color > .out/compose.log 2>&1 || true
  [[ "${KEEP:-0}" == 1 ]] || dc down -v --remove-orphans > /dev/null 2>&1 || true
}
trap cleanup EXIT
status=0
dc build -q || exit 1
dc up -d || exit 1

# The public server: devices create their own network and connect directly.
driver setup-public
driver traffic-full

echo; echo "--- blocking traffic between the two homes (direct connections impossible)"
block
driver expect-path mac ps5 none 40
driver expect-no-traffic
unblock
driver expect-path mac ps5 direct 90
driver traffic-basic

echo; echo "--- stopping the public server: direct connections keep working"
dc stop public > /dev/null
driver traffic-basic
driver expect-server mac unreachable 90
dc start public > /dev/null
driver expect-server mac connected 60

# A self-hosted server: codes from its dashboard, relay when direct fails.
driver setup-own
echo; echo "--- blocking traffic between the two homes: the own server relays"
block
driver expect-path mac ps5 relay 40
driver traffic-relay
unblock
driver expect-path mac ps5 direct 90

echo; echo "--- the Mac's router becomes strict (symmetric NAT, like many mobile networks)"
dc exec -T router2 sh /tests/router.sh symmetric
dc exec -T router1 sh /tests/router.sh flush
driver restart mac
driver expect-path mac ps5 relay 60
driver expect-not-direct mac ps5 45
echo; echo "--- the PS5's router offers UPnP and NAT-PMP"
dc exec -d router1 sh /tests/router.sh upnp
driver restart ps5
driver expect-mapping ps5 30
driver expect-path mac ps5 direct 90
driver traffic-basic
driver remove-mac

echo
[[ $status == 0 ]] && echo "ALL PASSED" || echo "SOME CHECKS FAILED (logs in tests/e2e/.out/compose.log)"
exit $status
