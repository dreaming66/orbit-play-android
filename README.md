# Orbit Play Android

Android client for PlayStation 5 & PlayStation 4 Remote Play combining the **Orbit Play / Orbit Link** helper & peer-to-peer / relay tunnel workflow with the native **chiaki-ng** C/C++ streaming engine.

## Features

- **Local & Away-from-Home Streaming**: Supports direct LAN discovery & PIN pairing as well as **Orbit Link** (`127.0.0.1` encrypted WireGuard tunnel via self-hosted or Orbit Link servers) and the **Orbit Play PS5 helper** (`orbit-play.elf` v0.8.1).
- **Low-Latency Media Pipeline**: Hardware/software `AMediaCodec` H.264/HEVC/HDR video decoding with burst catch-up frame drop and low-latency `Oboe` (`AAudio`) stereo output with overflow backlog trimming.
- **DualSense Controller Support**:
  - Bluetooth & USB controller input mapping, IMU gyroscope/accelerometer, and full touchpad pointer capture (including captured mouse/touchpad events).
  - DualSense adaptive triggers, haptic intensity, LED color, player indicator, and 4-channel USB audio haptics.
- **Reliability & Localization**:
  - Caps Senkusha MTU (`1180`) and increases Takion AV reorder window (`36ms`) over Orbit Link to avoid `smoltcp` 1280-byte IPv4 fragmentation loss.
  - Persists active session lease proof for instant stale-lease recovery on cold start and retries helper `busy` responses.
  - Clean shutdown stopping `Oboe` and `AMediaCodec` output threads immediately without background audio leaks.
  - Multi-language UI (`app/src/main/assets/i18n/`, 26 locales including full Simplified & Traditional Chinese).

## Building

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

## Upstream Projects & Licensing

This repository combines and modifies components from the following upstream open-source projects:

- **[chiaki-ng](https://github.com/streetpea/chiaki-ng)** (`third-party/chiaki-ng/` and `app/src/main/cpp/`): licensed under **AGPL-3.0-only with OpenSSL linking exception** (`LicenseRef-AGPL-3.0-only-OpenSSL`). Modifications include configurable `mtu_max` and `av_reorder_timeout_us`, decoder burst catch-up, safe output-thread teardown, and immediate Oboe stop hooks.
- **[Orbit Play PS5](https://github.com/saawant12/orbit-play-ps5)** & **[Orbit Link](https://github.com/saawant12/orbit-link)** (`native-link/` and `app/src/main/assets/orbit-play.elf`): client/engine/PS5 helper licensed under **GPL-3.0-or-later**; server component under **AGPL-3.0-or-later**.
- **[Google Oboe](https://github.com/google/oboe)** (`app/src/main/cpp/oboe/`): licensed under **Apache-2.0**.

Accordingly, the combined application is distributed under the terms of the **GNU Affero General Public License v3.0 (AGPL-3.0)** (preserving the upstream OpenSSL linking exception and compatible GPL-3.0-or-later / Apache-2.0 components). See [LICENSE](LICENSE) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for complete terms and third-party notices.
