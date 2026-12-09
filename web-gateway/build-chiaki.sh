#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
CHIAKI_SRC="$ROOT_DIR/third-party/chiaki-ng"
BUILD_DIR="$ROOT_DIR/web-gateway/.build/chiaki"
OUT_DIR="$ROOT_DIR/web-gateway/.build/out"

mkdir -p "$BUILD_DIR" "$OUT_DIR"

CMAKE_ARGS=(
  -S "$CHIAKI_SRC"
  -B "$BUILD_DIR"
  -G Ninja
  -DCMAKE_BUILD_TYPE=Release
  -DBUILD_SHARED_LIBS=OFF
  -DCHIAKI_ENABLE_TESTS=OFF
  -DCHIAKI_ENABLE_CLI=OFF
  -DCHIAKI_ENABLE_GUI=OFF
  -DCHIAKI_ENABLE_BOREALIS=OFF
  -DCHIAKI_ENABLE_FFMPEG_DECODER=OFF
  -DCHIAKI_LIB_ENABLE_OPUS=OFF
  -DCHIAKI_ENABLE_STEAMDECK_NATIVE=OFF
  -DCHIAKI_ENABLE_STEAM_SHORTCUT=OFF
  -DCHIAKI_ENABLE_SETSU=OFF
  -DCHIAKI_ENABLE_SPEEX=OFF
  -DCHIAKI_ENABLE_ANDROID=OFF
  -DCURL_USE_LIBSSH2=OFF
  -DCURL_BROTLI=OFF
  -DCURL_ZSTD=OFF
  -DUSE_NGHTTP2=OFF
  -DUSE_LIBIDN2=OFF
  -DCURL_USE_LIBPSL=OFF
)

if [[ -x "$ROOT_DIR/.build-venv/bin/python3" ]]; then
  CMAKE_ARGS+=(
    -DPYTHON_EXECUTABLE="$ROOT_DIR/.build-venv/bin/python3"
    -DPython3_EXECUTABLE="$ROOT_DIR/.build-venv/bin/python3"
  )
fi

if [[ "$(uname -s)" == "Darwin" ]]; then
  OPENSSL_PREFIX="$(brew --prefix openssl@3 2>/dev/null || echo /opt/homebrew/opt/openssl@3)"
  CMAKE_ARGS+=(
    -DOPENSSL_ROOT_DIR="$OPENSSL_PREFIX"
    -DOPENSSL_INCLUDE_DIR="$OPENSSL_PREFIX/include"
    -DCMAKE_PREFIX_PATH="$OPENSSL_PREFIX;/opt/homebrew"
    -DCMAKE_C_FLAGS="-I$OPENSSL_PREFIX/include"
    -DCMAKE_CXX_FLAGS="-I$OPENSSL_PREFIX/include"
  )
fi

cmake "${CMAKE_ARGS[@]}"
cmake --build "$BUILD_DIR" --target chiaki-lib -j"$(sysctl -n hw.ncpu 2>/dev/null || nproc)"

cp "$BUILD_DIR/lib/libchiaki.a" "$OUT_DIR/libchiaki.a"
cp "$BUILD_DIR/third-party/curl/lib/libcurl.a" "$OUT_DIR/libcurl.a"
cp "$BUILD_DIR/third-party/libgf_complete.a" "$OUT_DIR/libgf_complete.a"
cp "$BUILD_DIR/third-party/libjerasure.a" "$OUT_DIR/libjerasure.a"
cp "$BUILD_DIR/third-party/nanopb/libprotobuf-nanopb.a" "$OUT_DIR/libprotobuf-nanopb.a"
mkdir -p "$OUT_DIR/include/chiaki"
cp "$BUILD_DIR/lib/include/chiaki/config.h" "$OUT_DIR/include/chiaki/config.h"
echo "Prepared static libraries and headers in $OUT_DIR"
