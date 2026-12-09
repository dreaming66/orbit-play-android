# Third-Party Notices & Upstream Attribution

This repository builds upon and combines open-source projects. All original copyright notices, SPDX identifiers, and license texts are preserved in their respective directories.

## Primary Upstream Projects

1. **chiaki-ng** — https://github.com/streetpea/chiaki-ng
   - Directory: `third-party/chiaki-ng/`, native JNI & Android media bridge under `app/src/main/cpp/`
   - License: GNU Affero General Public License v3.0 only with OpenSSL linking exception (`LicenseRef-AGPL-3.0-only-OpenSSL`)
   - Modifications in this repository:
     - `third-party/chiaki-ng/lib/include/chiaki/session.h`, `lib/src/session.c`, `lib/src/senkusha.c`: configurable `mtu_max` cap for tunnel/relay transport and fallback MTU alignment.
     - `third-party/chiaki-ng/lib/include/chiaki/takion.h`, `lib/src/takion.c`, `lib/src/streamconnection.c`: configurable `av_reorder_timeout_us`.
     - `app/src/main/cpp/chiaki-jni.c`, `video-decoder.c`/`h`, `audio-output.cpp`/`h`: MediaCodec output catch-up frame drop, safe decoder output thread shutdown, immediate Oboe stop on session stop, audio overflow catch-up trimming, and DualSense USB HID/haptics JNI extensions.

2. **Orbit Play / Orbit Link** — https://github.com/saawant12/orbit-play-ps5 & https://github.com/saawant12/orbit-link
   - Directories: `macos/` (macOS desktop app), `native-link/` (`link-core`, `link-proto`, `link-node`, `link-ps5`, `link-android`, `link-server`), PS5 helper payload `app/src/main/assets/orbit-play.elf` (`v0.8.1`), and Android client integration in `app/src/main/java/dev/orbitplay/android/`
   - License:
     - `AGPL-3.0-only` (`macos/` desktop app and `chiaki-py` integration): see [macos/LICENSE](macos/LICENSE) & [macos/THIRD_PARTY_NOTICES.md](macos/THIRD_PARTY_NOTICES.md)
     - `GPL-3.0-or-later` (`link-core`, `link-proto`, `link-node`, `link-ps5`, `link-android`, PS5 helper): see [native-link/LICENSE](native-link/LICENSE)
     - `AGPL-3.0-or-later` (`link-server`): see [native-link/LICENSE-AGPL](native-link/LICENSE-AGPL)
   - Rust crate notices: see [native-link/THIRD_PARTY_NOTICES.md](native-link/THIRD_PARTY_NOTICES.md)

3. **chiaki-py** — https://github.com/Rothen/chiaki-py
   - Build lock & patches: `macos/locks/engine.json`, `macos/patches/chiaki-py-0.3.3-orbitplay.patch`, `macos/patches/chiaki-ng-0c4a45df-orbitplay.patch`
   - License: `AGPL-3.0-only` (wraps `chiaki-ng`, `FFmpeg` decode-only, `SDL2`, `PyQt6` — Qt 6.11.2 third-party notices archived in [macos/licenses/qt-6.11.2-notices.txt](macos/licenses/qt-6.11.2-notices.txt))

4. **Google Oboe** — https://github.com/google/oboe
   - Directory: `app/src/main/cpp/oboe/`
   - License: Apache License 2.0 ([app/src/main/cpp/oboe/LICENSE](app/src/main/cpp/oboe/LICENSE))

## Additional Bundled Third-Party Libraries (via `chiaki-ng` / `native-link`)

- `boringtun` 0.7.1 (`native-link/vendor/boringtun-0.7.1/`): BSD-3-Clause (https://github.com/cloudflare/boringtun)
- `curl`, `nanopb`, `jerasure`, `gf-complete`, `cpp-steam-tools` (`third-party/chiaki-ng/third-party/`): respective upstream open-source licenses retained inside each subdirectory.
- `OpenSSL` / `Opus` / `json-c` / `miniupnpc`: built via CMake ExternalProject during native Android build under their respective upstream licenses.
