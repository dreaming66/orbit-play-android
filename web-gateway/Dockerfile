# syntax=docker/dockerfile:1
FROM golang:1.24-bookworm AS build

RUN apt-get update && apt-get install -y --no-install-recommends \
    cmake ninja-build pkg-config git python3 python3-protobuf \
    libssl-dev libjson-c-dev libminiupnpc-dev libevent-dev zlib1g-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /src
COPY third-party/chiaki-ng ./third-party/chiaki-ng
COPY web-gateway ./web-gateway

RUN cd web-gateway && ./build-chiaki.sh
RUN cd web-gateway && CGO_ENABLED=1 go build -ldflags="-s -w" -o /usr/local/bin/orbit-web-gateway .

FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates libssl3 libjson-c5 libminiupnpc17 libevent-2.1-7 zlib1g \
    && rm -rf /var/lib/apt/lists/*

COPY --from=build /usr/local/bin/orbit-web-gateway /usr/local/bin/orbit-web-gateway
ENV ORBIT_GATEWAY_LISTEN=0.0.0.0:8090 \
    ORBIT_GATEWAY_DATA=/data
VOLUME ["/data"]
EXPOSE 8090/tcp
ENTRYPOINT ["orbit-web-gateway"]
