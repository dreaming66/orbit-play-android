FROM alpine:3.22
# miniupnpd uses the legacy iptables interface, so the router does too.
RUN apk add --no-cache iptables iptables-legacy iproute2 conntrack-tools miniupnpd
ENTRYPOINT ["sh", "/tests/router.sh"]
