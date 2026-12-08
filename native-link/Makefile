# Orbit Link, the network behind Orbit Play's play away from home. Everything
# except the macOS node builds in Docker. The PS5 side is linked into the Orbit
# Play helper (../ps5: make payload).
# Set ORBIT_LINK_PUBLIC_SERVER=https://... to offer a public server during setup.
# The PS5 build image is shared with the Orbit Play helper (../ps5/tools/Dockerfile.sdk).
PS5_IMAGE ?= orbit-play-sdk:0.5
SERVER_IMAGE ?= orbit-link-server:dev
DOCKER_RUN = docker run --rm -v "$(CURDIR):/work" -w /work \
	-v orbit-link-cargo:/usr/local/cargo/registry -v orbit-link-target:/work/target \
	-e CC=clang -e HOST_CC=clang -e ORBIT_LINK_PUBLIC_SERVER -e ORBIT_LINK_NO_PORTMAP \
	-e CARGO_TARGET_AARCH64_UNKNOWN_LINUX_GNU_LINKER=clang \
	-e CARGO_TARGET_X86_64_UNKNOWN_LINUX_GNU_LINKER=clang $(PS5_IMAGE)

.PHONY: help image test ps5 linux mac server e2e clean
help:
	@echo "make image    build the toolchain image (PS5 SDK + Rust)"
	@echo "make test     unit tests"
	@echo "make ps5      build the PS5 engine library for the Orbit Play helper in build/ps5"
	@echo "make linux    build the Linux helper in dist/"
	@echo "make mac      build dist/orbit-link-mac.zip (on a Mac with rustup)"
	@echo "make server   build the server container image ($(SERVER_IMAGE))"
	@echo "make e2e      end-to-end test in Docker (two NAT'd homes, public and own server)"

image:
	docker build -f ../ps5/tools/Dockerfile.sdk -t $(PS5_IMAGE) ../ps5/tools

test:
	$(DOCKER_RUN) cargo test --locked --workspace --exclude link-ps5

ps5:
	$(DOCKER_RUN) bash ps5/build.sh

linux:
	$(DOCKER_RUN) bash -c 'cargo build --release --locked -p link-node && mkdir -p dist && \
		cp target/release/orbit-link-node "dist/orbit-link-node-linux-$$(uname -m)"'

mac:
	tools/build-mac.sh

server:
	docker build -f docker/Dockerfile --target server -t $(SERVER_IMAGE) .

e2e:
	tests/e2e/run.sh

clean:
	rm -rf build dist
	docker volume rm orbit-link-target 2>/dev/null || true
