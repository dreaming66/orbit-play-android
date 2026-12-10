ARG GO_IMAGE=golang:1.24-bookworm
ARG RUNTIME_IMAGE=debian:bookworm-slim
FROM ${GO_IMAGE} AS build

RUN apt-get update && apt-get install -y --no-install-recommends \
    cmake ninja-build pkg-config git python3 python3-protobuf protobuf-compiler \
    libssl-dev libjson-c-dev libminiupnpc-dev libevent-dev zlib1g-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /src
COPY third-party/chiaki-ng ./third-party/chiaki-ng
COPY web-gateway ./web-gateway

RUN cd web-gateway && rm -rf .build orbit-web-gateway data && ./build-chiaki.sh
RUN cd web-gateway && GOPROXY=https://goproxy.cn,direct CGO_ENABLED=1 go build -ldflags="-s -w" -o /usr/local/bin/orbit-web-gateway .

FROM ${RUNTIME_IMAGE}
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates libssl3 libjson-c5 libminiupnpc17 libevent-2.1-7 zlib1g \
    && rm -rf /var/lib/apt/lists/*

COPY --from=build /usr/local/bin/orbit-web-gateway /usr/local/bin/orbit-web-gateway
ENV ORBIT_GATEWAY_LISTEN=0.0.0.0:54890 \
    ORBIT_GATEWAY_WEBRTC_PORT=54891 \
    ORBIT_GATEWAY_AUTO_TLS=true \
    ORBIT_GATEWAY_DATA=/data
VOLUME ["/data"]
EXPOSE 54890/tcp 54891/udp 54891/tcp
ENTRYPOINT ["orbit-web-gateway"]
