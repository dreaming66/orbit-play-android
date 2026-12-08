#!/usr/bin/env bash
# Orbit Link server installer: writes .env, builds and starts the server.
set -euo pipefail
cd "$(dirname "$0")"

say() { printf '%s\n' "$*"; }
yes_no() { # yes_no "question" default(y|n)
  local answer
  read -rp "$1 [$( [[ $2 == y ]] && echo Y/n || echo y/N )] " answer
  answer=${answer:-$2}
  [[ $answer == [yY]* ]]
}
command -v docker > /dev/null || { say "Docker is required: https://docs.docker.com/engine/install/"; exit 1; }
docker compose version > /dev/null 2>&1 || { say "Docker Compose v2 is required (docker compose ...)."; exit 1; }

if [[ -f .env ]]; then
  say "Keeping the existing .env."
else
  say "Orbit Link server setup"
  say
  read -rp "Public address of this server (domain or IP; empty to set it later in the dashboard): " host
  read -rp "Domain for an HTTPS dashboard (optional; needs DNS to this server and TCP 80/443 open): " domain
  relay=on
  yes_no "Relay traffic when two devices cannot connect directly (uses this server's bandwidth)?" y || relay=off
  open=off
  yes_no "Let anyone create a network here (a public server)?" n && open=on
  password=$(LC_ALL=C tr -dc 'a-km-z2-9' < /dev/urandom | head -c 20 || true)
  bind=0.0.0.0
  proxy=
  if [[ -n "$domain" ]]; then
    bind=127.0.0.1
    proxy=on
    [[ -n "$host" ]] || host=$domain
  fi
  sed -e "s|^ORBIT_LINK_PUBLIC_HOST=.*|ORBIT_LINK_PUBLIC_HOST=$host|" \
      -e "s|^ORBIT_LINK_ADMIN_PASSWORD=.*|ORBIT_LINK_ADMIN_PASSWORD=$password|" \
      -e "s|^ORBIT_LINK_RELAY=.*|ORBIT_LINK_RELAY=$relay|" \
      -e "s|^ORBIT_LINK_OPEN_NETWORKS=.*|ORBIT_LINK_OPEN_NETWORKS=$open|" \
      -e "s|^ORBIT_LINK_DASHBOARD_BIND=.*|ORBIT_LINK_DASHBOARD_BIND=$bind|" \
      -e "s|^ORBIT_LINK_DOMAIN=.*|ORBIT_LINK_DOMAIN=$domain|" \
      -e "s|^ORBIT_LINK_TRUST_PROXY=.*|ORBIT_LINK_TRUST_PROXY=$proxy|" \
      .env.example > .env
  chmod 600 .env
fi

set -a; source .env; set +a
profile=()
[[ -n "${ORBIT_LINK_DOMAIN:-}" ]] && profile=(--profile https)
say "Building and starting Orbit Link (the first build takes a few minutes)..."
docker compose ${profile[@]+"${profile[@]}"} up -d --build

if [[ -n "${ORBIT_LINK_DOMAIN:-}" ]]; then
  address="https://${ORBIT_LINK_DOMAIN}"
else
  address="http://${ORBIT_LINK_PUBLIC_HOST:-<this server>}:${ORBIT_LINK_DASHBOARD_PORT:-8080}"
fi
say
say "Orbit Link is running."
say "  Dashboard:   $address"
if [[ -n "${ORBIT_LINK_ADMIN_PASSWORD:-}" ]]; then
  say "  Password:    ${ORBIT_LINK_ADMIN_PASSWORD}   (saved in .env)"
else
  say "  Password:    see 'docker compose logs orbit-link'"
fi
say "  Firewall:    allow UDP ${ORBIT_LINK_UDP_PORT:-41700}$( [[ -n "${ORBIT_LINK_DOMAIN:-}" ]] && echo ", TCP 80 and 443" || echo " and TCP ${ORBIT_LINK_DASHBOARD_PORT:-8080}")"
say
say "Next: open the dashboard, create a network and enter its code on your PS5."
say "Devices use \"My own server\" with the address $address"
