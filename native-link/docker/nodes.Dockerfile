# Builds Orbit Link's computer node for Linux (x64, arm64) and Windows (x64)
# from one image: Debian 12's glibc 2.36 keeps the Linux binaries runnable on
# older systems than the Orbit Play app needs, and MinGW-w64 builds Windows.
#   docker build -f docker/nodes.Dockerfile -t orbit-link-nodes:1.95 docker
ARG RUST_IMAGE=rust:1.95.0-slim-bookworm
FROM ${RUST_IMAGE}
RUN apt-get update \
    && case "$(dpkg --print-architecture)" in \
         arm64) cross="gcc-x86-64-linux-gnu libc6-dev-amd64-cross" ;; \
         amd64) cross="gcc-aarch64-linux-gnu libc6-dev-arm64-cross" ;; \
       esac \
    && apt-get install -y --no-install-recommends gcc libc6-dev gcc-mingw-w64-x86-64 $cross \
    && rm -rf /var/lib/apt/lists/* \
    && rustup target add x86_64-unknown-linux-gnu aarch64-unknown-linux-gnu x86_64-pc-windows-gnu
ENV CC_x86_64_unknown_linux_gnu=x86_64-linux-gnu-gcc \
    CC_aarch64_unknown_linux_gnu=aarch64-linux-gnu-gcc \
    CC_x86_64_pc_windows_gnu=x86_64-w64-mingw32-gcc \
    CARGO_TARGET_X86_64_UNKNOWN_LINUX_GNU_LINKER=x86_64-linux-gnu-gcc \
    CARGO_TARGET_AARCH64_UNKNOWN_LINUX_GNU_LINKER=aarch64-linux-gnu-gcc \
    CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER=x86_64-w64-mingw32-gcc
WORKDIR /work
