#!/bin/sh
# A home router: NAT from the home network to the "internet"; nothing comes in
# unless it answers something that went out (like most home routers).
#   router.sh                 start the router
#   router.sh block IP        drop all traffic to and from IP (another home)
#   router.sh unblock IP
#   router.sh symmetric       a new outside port for every destination (strict
#                             NAT, like many mobile networks), anywhere in the range
#   router.sh carrier         a new outside port for every destination, handed
#                             out from a block in order (like many mobile carriers)
#   router.sh upnp            start UPnP and NAT-PMP (miniupnpd)
#   router.sh flush           forget all connections
set -e
iptables() { iptables-legacy "$@"; }
wan=$(ip -o -4 addr show | awk '$4 ~ /^11\.77\.0\./ {print $2}')
lan=$(ip -o -4 addr show | awk '$4 ~ /^172\.31\./ {print $2}')
lan_net=$(ip -o -4 addr show dev "$lan" | awk '{print $4}' | sed 's#\.[0-9]*/#.0/#')
case "${1:-}" in
  block) iptables -I FORWARD 1 -s "$2" -j DROP; iptables -I FORWARD 1 -d "$2" -j DROP; exit 0 ;;
  unblock) iptables -D FORWARD -s "$2" -j DROP; iptables -D FORWARD -d "$2" -j DROP; exit 0 ;;
  flush) conntrack -F 2>/dev/null || true; exit 0 ;;
  symmetric)
    iptables -t nat -F POSTROUTING
    iptables -t nat -A POSTROUTING -o "$wan" -j MASQUERADE --random-fully
    conntrack -F 2>/dev/null || true
    exit 0 ;;
  carrier)
    iptables -t nat -F POSTROUTING
    iptables -t nat -A POSTROUTING -o "$wan" -p udp -j MASQUERADE --to-ports 30000-30999
    iptables -t nat -A POSTROUTING -o "$wan" -j MASQUERADE
    conntrack -F 2>/dev/null || true
    exit 0 ;;
  upnp)
    iptables -t nat -N MINIUPNPD; iptables -t nat -I PREROUTING -i "$wan" -j MINIUPNPD
    iptables -t nat -N MINIUPNPD-POSTROUTING; iptables -t nat -I POSTROUTING -o "$wan" -j MINIUPNPD-POSTROUTING
    iptables -N MINIUPNPD; iptables -I FORWARD 1 -i "$wan" ! -o "$wan" -j MINIUPNPD
    cat > /tmp/miniupnpd.conf <<CONF
ext_ifname=$wan
listening_ip=$lan
http_port=5000
enable_natpmp=yes
enable_upnp=yes
secure_mode=yes
system_uptime=yes
uuid=4f726269-744c-696e-6b00-000000000001
upnp_forward_chain=MINIUPNPD
upnp_nat_chain=MINIUPNPD
upnp_nat_postrouting_chain=MINIUPNPD-POSTROUTING
allow 1024-65535 $lan_net 1024-65535
deny 0-65535 0.0.0.0/0 0-65535
CONF
    exec miniupnpd -f /tmp/miniupnpd.conf -d ;;
esac
# The "internet" is on-link. Without this, the default route would lead
# through Docker's host straight into the other home, bypassing every NAT.
ip route del default 2>/dev/null || true
iptables -t nat -A POSTROUTING -o "$wan" -j MASQUERADE
# Like real home routers, drop unsolicited packets to the router itself. This
# matters for hole punching: an accepted unsolicited packet leaves a tracked
# connection that makes the NAT pick another port for the reply direction.
iptables -A INPUT -i "$wan" -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
iptables -A INPUT -i "$wan" -j DROP
iptables -A FORWARD -i "$wan" -o "$lan" -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
iptables -A FORWARD -i "$wan" -o "$lan" -j DROP
iptables -A FORWARD -i "$lan" -o "$wan" -j ACCEPT
echo "router: $lan ($lan_net) -> $wan"
exec sleep infinity
