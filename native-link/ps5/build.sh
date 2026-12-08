#!/usr/bin/env bash
# Builds Orbit Link's engine for the Orbit Play helper: liblink_ps5.a and the
# PS5 runtime adapters, in $1 (default build/ps5). Runs inside the PS5 build
# image (ps5/tools/Dockerfile.sdk); ps5/tools/build-payload.sh links them into
# the helper's ELF.
set -euo pipefail
link_dir=$(cd "$(dirname "$0")/.." && pwd)
out=${1:-$link_dir/build/ps5}
mkdir -p "$out"
out=$(cd "$out" && pwd)
cd "$link_dir"
SDK=${PS5_PAYLOAD_SDK:-/opt/ps5-payload-sdk}
export RUSTC_BOOTSTRAP=1
export RUST_LIBC_UNSTABLE_FREEBSD_VERSION=11
export CARGO_TARGET_DIR=${CARGO_TARGET_DIR:-$PWD/target}
export HOST_CC=clang CC=clang
export CARGO_TARGET_AARCH64_UNKNOWN_LINUX_GNU_LINKER=clang
export CARGO_TARGET_X86_64_UNKNOWN_LINUX_GNU_LINKER=clang
export CC_x86_64_ps5_freebsd=$SDK/bin/prospero-clang
export AR_x86_64_ps5_freebsd=$SDK/bin/prospero-ar
# cc-rs infers an invalid LLVM triple from the custom target; use the SDK's.
export CFLAGS_x86_64_ps5_freebsd="--target=x86_64-sie-ps5 -mno-red-zone -femulated-tls -include $PWD/ps5/platform/compat.h"
python3 ps5/prepare-rust-std.py
cargo build --release --locked -p link-ps5 \
  --target ps5/x86_64-ps5-freebsd.json -Z json-target-spec \
  -Z build-std=std,panic_abort
cp "$CARGO_TARGET_DIR/x86_64-ps5-freebsd/release/liblink_ps5.a" "$out/"
# freebsd11.c includes the other C adapters.
"$SDK/bin/prospero-clang" -O2 -Wall -Wextra -Werror -c ps5/platform/freebsd11.c -o "$out/platform-compat.o"
"$SDK/bin/prospero-clang" -c ps5/platform/syscalls.S -o "$out/platform-syscalls.o"
# Link flags for the final ELF: the syscall trampolines plus the fcntl adapter.
{ cat ps5/platform/syscalls.link; echo -Wl,--wrap=fcntl; } > "$out/link-flags"
ls -l "$out"
