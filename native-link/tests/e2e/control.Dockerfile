FROM alpine:3.22
RUN apk add --no-cache python3 iperf3
ENTRYPOINT ["sleep", "infinity"]
