#!/bin/sh
# Runs inside the Linux build container with the repository mounted at /work.
# Builds the patched engine, runs the app tests and packages the AppImage.
# The PS5 helper must already be built on the host (make payload).
set -eu
cd /work
# The mounted repository belongs to the host user; this container-only setting
# lets Git read it and the engine source checkout.
git config --global --add safe.directory '*'
arch="$(uname -m)"
tag="linux-$([ "$arch" = aarch64 ] && echo arm64 || echo x64)"
venv="/work/.cache/venv-linux-$arch"
helper=/work/ps5/build/orbit-play.elf
test -f "$helper" || { echo "Build the PS5 helper first: make payload" >&2; exit 1; }
[ -x "$venv/bin/python" ] || python3.14 -m venv "$venv"
export PIP_DEFAULT_TIMEOUT=120
"$venv/bin/python" -m pip install --quiet -r app/requirements.txt -r app/requirements-build.txt
(cd app && "$venv/bin/python" tools/setup-controller.py)
"$venv/bin/python" app/tools/setup-engine.py
# The app tests start the Orbit Link node this package bundles (make link-nodes),
# not the host's development build in link/target.
ORBIT_PLAY_LINK_NODE="/work/link/dist/node/$tag/orbit-link-node"
test -x "$ORBIT_PLAY_LINK_NODE" || { echo "Build the Orbit Link nodes first: make link-nodes" >&2; exit 1; }
export ORBIT_PLAY_LINK_NODE
(cd app && "$venv/bin/python" -m unittest discover -s tests)
(cd app && "$venv/bin/python" tools/package.py --helper "$helper" --installer)
# Record the exact Python packages this build used, next to the macOS lock.
"$venv/bin/python" -m pip list --format=freeze --exclude pip --exclude setuptools > "app/locks/$tag-py314.txt"
echo "Linux $arch build ready in dist/$tag/ for make release."
