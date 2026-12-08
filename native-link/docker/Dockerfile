# syntax=docker/dockerfile:1
# Orbit Link server image (default target) and the Linux node used for tests.
ARG RUST_IMAGE=rust:1.95.0-slim-trixie
ARG RUNTIME_IMAGE=debian:trixie-slim

FROM ${RUST_IMAGE} AS build
WORKDIR /src
COPY Cargo.toml Cargo.lock ./
COPY crates crates
COPY vendor vendor
RUN --mount=type=cache,target=/usr/local/cargo/registry \
    --mount=type=cache,target=/src/target \
    cargo build --release --locked -p link-server -p link-node \
    && install -m 0755 target/release/orbit-link-server target/release/orbit-link-node /usr/local/bin/

FROM ${RUNTIME_IMAGE} AS node
RUN apt-get update && apt-get install -y --no-install-recommends python3 iperf3 iproute2 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=build /usr/local/bin/orbit-link-node /usr/local/bin/
ENTRYPOINT ["orbit-link-node"]

FROM ${RUNTIME_IMAGE} AS server
RUN useradd --system --uid 10001 --home-dir /data --no-create-home orbit \
    && mkdir -p /data && chown orbit /data
COPY --from=build /usr/local/bin/orbit-link-server /usr/local/bin/
USER orbit
ENV ORBIT_LINK_DATA=/data
VOLUME ["/data"]
EXPOSE 8080/tcp 41700/udp
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s CMD ["orbit-link-server", "healthcheck"]
ENTRYPOINT ["orbit-link-server"]
