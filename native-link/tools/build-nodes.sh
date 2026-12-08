#!/usr/bin/env bash
# Builds the computer node that Orbit Play bundles, in dist/node/<platform>/:
# Linux x64 and arm64 and Windows x64 in Docker (docker/nodes.Dockerfile), and
# on a Mac also macOS for its own architecture and the other one.
set -euo pipefail
cd "$(dirname "$0")/.."
image=${NODES_IMAGE:-orbit-link-nodes:1.95}
docker image inspect "$image" > /dev/null 2>&1 || docker build -f docker/nodes.Dockerfile -t "$image" docker
docker run --rm -v "$PWD:/work" -w /work -v orbit-link-cargo:/usr/local/cargo/registry \
  -v orbit-link-nodes-target:/target -e CARGO_TARGET_DIR=/target "$image" bash -c '
    set -euo pipefail
    native=$(uname -m | sed s/arm64/aarch64/)
    for pair in linux-x64:x86_64-unknown-linux-gnu linux-arm64:aarch64-unknown-linux-gnu windows-x64:x86_64-pc-windows-gnu; do
      platform=${pair%%:*}; target=${pair#*:}
      # The native target uses the system compiler, not a cross one.
      if [[ $target == $native-unknown-linux-gnu ]]; then unset "CC_${target//-/_}"; export "CARGO_TARGET_$(echo ${target//-/_} | tr a-z A-Z)_LINKER=gcc"; fi
      cargo build --release --locked -p link-node --target "$target"
      name=orbit-link-node; [[ $platform == windows-* ]] && name=orbit-link-node.exe
      mkdir -p "dist/node/$platform"
      install -m 0755 "/target/$target/release/$name" "dist/node/$platform/$name"
    done'
if [[ $(uname -s) == Darwin ]]; then
  for pair in macos-arm64:aarch64-apple-darwin macos-x64:x86_64-apple-darwin; do
    platform=${pair%%:*}; target=${pair#*:}
    rustup target add "$target" > /dev/null
    # Same minimum macOS as the Orbit Play app (app/tools/build-deps.py, MACOS_MINIMUM).
    MACOSX_DEPLOYMENT_TARGET=15.0 cargo build --release --locked -p link-node --target "$target"
    mkdir -p "dist/node/$platform"
    install -m 0755 "target/$target/release/orbit-link-node" "dist/node/$platform/orbit-link-node"
    codesign --force --sign - "dist/node/$platform/orbit-link-node"
  done
fi
(cd dist/node && find . -type f | sort | xargs shasum -a 256)
