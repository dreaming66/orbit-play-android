#!/bin/sh
# Build the Intel (x86_64) macOS app on an Apple Silicon Mac under Rosetta.
# Needs an existing x86_64 Homebrew in /usr/local. Homebrew's installer no longer
# supports Intel or Rosetta, so Intel builds are deferred until the dependencies
# come from another source (docs/BETA.md).
# The PS5 helper must already be built (make payload). Run from the repository root.
set -eu
[ "$(uname -m)" = x86_64 ] || exec arch -x86_64 /bin/sh "$0" "$@"
brew=/usr/local/bin/brew
test -x "$brew" || { echo "Install the x86_64 Homebrew in /usr/local first (see this script)." >&2; exit 1; }
helper="$PWD/ps5/build/orbit-play.elf"
test -f "$helper" || { echo "Build the PS5 helper first: make payload" >&2; exit 1; }
# The engine's native prerequisites (docs/NATIVE_ENGINE.md), without FFmpeg and
# SDL2, which app/tools/build-deps.py builds from pinned source.
"$brew" install python@3.14 cmake ninja pkgconf nasm protobuf openssl@3 fmt opus json-c \
  miniupnpc libevent speexdsp hidapi fftw little-cms2 vulkan-headers vulkan-loader
export PATH="/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
venv="$PWD/.cache/venv-macos-x86_64"
[ -x "$venv/bin/python" ] || /usr/local/bin/python3.14 -m venv "$venv"
"$venv/bin/python" -m pip install --quiet -r app/requirements.txt -r app/requirements-build.txt
(cd app && "$venv/bin/python" tools/setup-controller.py)
"$venv/bin/python" app/tools/setup-engine.py
(cd app && "$venv/bin/python" -m unittest discover -s tests)
(cd app && "$venv/bin/python" tools/package.py --helper "$helper" --installer)
"$venv/bin/python" app/tools/verify-mac.py "dist/macos-x64/Orbit Play.app"
"$venv/bin/python" -m pip list --format=freeze --exclude pip --exclude setuptools > app/locks/macos-x64-py314.txt
echo "Intel Mac build ready in dist/macos-x64/ for make release."
