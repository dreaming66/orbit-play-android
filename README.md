# Orbit Play (Android & macOS)

Android and macOS clients for PlayStation 5 & PlayStation 4 Remote Play combining the **Orbit Play / Orbit Link** helper & peer-to-peer / relay tunnel workflow with the native **chiaki-ng** C/C++ streaming engine.

## Features

- **Local & Away-from-Home Streaming**: Supports direct LAN discovery & PIN pairing as well as **Orbit Link** (`127.0.0.1` encrypted WireGuard tunnel via self-hosted or Orbit Link servers) and the **Orbit Play PS5 helper** (`orbit-play.elf` v0.8.1).
- **Low-Latency Media Pipeline**:
  - **Android**: Hardware/software `AMediaCodec` H.264/HEVC/HDR video decoding with burst catch-up frame drop and low-latency `Oboe` (`AAudio`) stereo output with overflow backlog trimming.
  - **macOS (`macos/`)**: Python 3.14 + `PyQt6` + patched `chiaki-py` (`VideoToolbox` hardware decoding, `miniaudio` audio sink, DualSense USB/Bluetooth adaptive triggers & IMU/touchpad).
- **DualSense Controller Support**:
  - Bluetooth & USB controller input mapping, IMU gyroscope/accelerometer, and full touchpad pointer capture (including captured mouse/touchpad events).
  - DualSense adaptive triggers, haptic intensity, LED color, player indicator, and 4-channel USB audio haptics.
- **Reliability & Localization**:
  - Caps Senkusha MTU (`1180`) and increases Takion AV reorder window (`36ms`) over Orbit Link to avoid `smoltcp` 1280-byte IPv4 fragmentation loss (`macos/patches/chiaki-ng-0c4a45df-orbitplay.patch` on macOS and `third-party/chiaki-ng/` on Android).
  - Raises `native-link` (`smoltcp`) IPv4 reassembly buffer count to 32 (`native-link/crates/link-core/Cargo.toml`) to prevent burst packet drops over tunnel links.
  - Cold-start one-click **Start playing** on already-paired consoles, persists active session lease proof for instant stale-lease recovery after abrupt exits, retries helper `busy`/`link_busy` responses up to 20s, and preserves `find_away` timeouts and port forwarding.
  - Multi-language UI (`app/src/main/assets/i18n/` and `macos/i18n/`, 26 locales including full Simplified & Traditional Chinese).

## Building Android

### Prerequisites
- Android Studio / Android SDK (`compileSdk 36`, `targetSdk 35`, `minSdk 26`)
- Android NDK `27.2.12479018` and CMake `3.22.1+`
- JDK 17 or 21
- Python 3 with `protobuf` (required by `nanopb` during CMake configure, e.g. in `.build-venv`)
- *(Optional)* Rust toolchain (`1.85+`) with `cargo-ndk` if rebuilding `app/src/main/cpp/prebuilt/*/liborbit_link_android.a` from `native-link/`

### Steps
1. Create `local.properties` at the repository root (gitignored) pointing to your local SDK / CMake:
   ```properties
   sdk.dir=/path/to/Android/sdk
   cmake.dir=/path/to/cmake-prefix
   ```
2. Build debug APK and run JVM unit tests:
   ```sh
   ./gradlew assembleDebug testDebugUnitTest
   ```
3. Configure your own PS5 IP / Orbit Link server at runtime in **Console setup**. No personal servers, console addresses, tokens, or pairing keys are stored in this repository.

## Building macOS (`macos/`)

### Prerequisites (Apple Silicon / macOS 15+)
- Xcode command line tools & full Xcode (for SDK headers)
- Homebrew packages:
  ```sh
  brew install python@3.14 cmake ninja pkgconf openssl@3 opus json-c little-cms2 protobuf fmt miniupnpc libevent speexdsp hidapi fftw vulkan-headers vulkan-loader
  ```
- Rust toolchain (`cargo`) for `native-link` (`orbit-link-node`)

### Steps
```sh
# 1. Build native-link host binary (orbit-link-node)
cd native-link && MACOSX_DEPLOYMENT_TARGET=15.0 cargo build --release -p link-node && cd ..

# 2. Set up Python venv, SDL3 controller runtime, FFmpeg/SDL2/expat deps, and patched chiaki-py engine
cd macos && /opt/homebrew/bin/python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt -r requirements-build.txt
.venv/bin/python tools/setup-controller.py
.venv/bin/python tools/setup-engine.py

# 3. Run unit tests & build portable Orbit Play.app
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python tools/package.py --helper ../app/src/main/assets/orbit-play.elf
```

## Upstream Projects & Licensing

This repository combines and modifies components from the following upstream open-source projects:

- **[chiaki-ng](https://github.com/streetpea/chiaki-ng)** (`third-party/chiaki-ng/`, `app/src/main/cpp/`, and `macos/patches/chiaki-ng-0c4a45df-orbitplay.patch`): licensed under **AGPL-3.0-only with OpenSSL linking exception** (`LicenseRef-AGPL-3.0-only-OpenSSL`). Modifications include configurable `mtu_max` and `av_reorder_timeout_us` (auto-applied for Orbit Link `127.0.0.1` / `::1`), decoder burst catch-up, safe output-thread teardown, and immediate Oboe stop hooks.
- **[chiaki-py](https://github.com/Rothen/chiaki-py)** (`macos/locks/engine.json` & `macos/patches/chiaki-py-0.3.3-orbitplay.patch`): Python/pybind11 & Qt wrapper around `chiaki-ng`, licensed under **AGPL-3.0-only** (`macos/LICENSE`).
- **[Orbit Play PS5](https://github.com/saawant12/orbit-play-ps5)** & **[Orbit Link](https://github.com/saawant12/orbit-link)** (`macos/`, `native-link/`, and `app/src/main/assets/orbit-play.elf`): desktop app licensed under **AGPL-3.0-only**, Orbit Link client/engine/PS5 helper under **GPL-3.0-or-later**, and server component under **AGPL-3.0-or-later**.
- **[Google Oboe](https://github.com/google/oboe)** (`app/src/main/cpp/oboe/`): licensed under **Apache-2.0**.

Accordingly, the combined repository is distributed under the terms of the **GNU Affero General Public License v3.0 (AGPL-3.0)** (preserving the upstream OpenSSL linking exception and compatible GPL-3.0-or-later / Apache-2.0 components). See [LICENSE](LICENSE), [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md), and [macos/THIRD_PARTY_NOTICES.md](macos/THIRD_PARTY_NOTICES.md) for complete terms and third-party notices.
