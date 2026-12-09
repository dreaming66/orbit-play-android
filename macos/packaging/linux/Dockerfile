# Linux build environment for Orbit Play (x64 or arm64, matching the Docker
# platform). FFmpeg is not installed from Ubuntu: app/tools/build-deps.py builds
# the pinned decode-only FFmpeg, and also cross-compiles the Windows one with
# MinGW-w64. Build the image, then run build.sh with the repository at /work:
#   docker build --platform linux/arm64 -t orbit-play-linux:arm64 app/packaging/linux
#   docker run --rm --platform linux/arm64 -v "$PWD:/work" orbit-play-linux:arm64
FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates curl git gnupg software-properties-common file desktop-file-utils \
    && add-apt-repository -y ppa:deadsnakes/ppa && apt-get update \
    && apt-get install -y --no-install-recommends \
      python3.14 python3.14-dev python3.14-venv \
      build-essential ninja-build cmake pkg-config nasm patchelf \
      protobuf-compiler libprotobuf-dev \
      libopus-dev libjson-c-dev libminiupnpc-dev libpsl-dev libevdev-dev libevent-dev \
      libgf-complete-dev libspeexdsp-dev libidn2-dev libnghttp2-dev libssh2-1-dev \
      libfmt-dev \
      libsdl2-dev libhidapi-dev libssl-dev libfftw3-dev liblcms2-dev libvulkan-dev zlib1g-dev \
      libplacebo-dev libx11-dev \
      libgl1 libegl1 libxkbcommon0 libxkbcommon-x11-0 libfontconfig1 libdbus-1-3 libnss3 \
      libxcomposite1 libxdamage1 libxrandr2 libxtst6 libxi6 libasound2t64 libxkbfile1 \
      libxshmfence1 libgbm1 libdrm2 libxcb-cursor0 libxcb-icccm4 libxcb-keysyms1 \
      libxcb-shape0 libxcb-xinerama0 libxcb-randr0 libxcb-render-util0 libxcb-image0 \
      libpulse0 libudev1 libwebpdemux2 libwebpmux3 libminizip1t64 libsnappy1v5 \
      gcc-mingw-w64-x86-64 binutils-mingw-w64-x86-64 \
    && rm -rf /var/lib/apt/lists/*
# appimagetool 1.9.1 and the AppImage runtime it embeds, fetched once here so
# packaging itself needs no network.
RUN arch="$(uname -m)" \
    && curl -fsSL -o /usr/local/bin/appimagetool \
       "https://github.com/AppImage/appimagetool/releases/download/1.9.1/appimagetool-${arch}.AppImage" \
    && curl -fsSL -o /usr/local/share/appimage-runtime \
       "https://github.com/AppImage/type2-runtime/releases/download/continuous/runtime-${arch}" \
    && sha256sum /usr/local/bin/appimagetool /usr/local/share/appimage-runtime \
    # Blank the AppImage marker bytes in the ELF header: Docker's x64 emulation
    # does not recognise the file as a program while they are set.
    && printf '\000\000\000' | dd of=/usr/local/bin/appimagetool bs=1 seek=8 count=3 conv=notrunc \
    && chmod 755 /usr/local/bin/appimagetool
ENV APPIMAGE_RUNTIME=/usr/local/share/appimage-runtime
# Source package index, so app/tools/native-inventory.py can record the exact
# Ubuntu source of every bundled library (apt-get source --print-uris).
RUN sed -i 's/^Types: deb$/Types: deb deb-src/' /etc/apt/sources.list.d/ubuntu.sources && apt-get update
# AppImages need FUSE; containers do not have it, so the tool extracts itself.
ENV APPIMAGE_EXTRACT_AND_RUN=1 QT_QPA_PLATFORM=offscreen
WORKDIR /work
CMD ["sh", "app/packaging/linux/build.sh"]
