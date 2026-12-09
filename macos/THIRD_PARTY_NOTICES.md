# Third-party notices

The player uses [chiaki-py](https://github.com/Rothen/chiaki-py) 0.3.3, locally built
as `0.3.3+orbitplay.3` with [Orbit Play's patch](patches/chiaki-py-0.3.3-orbitplay.patch)
(controller initialization, controller feedback, microphone and touchpad), an
AGPL-3.0-only Python binding around [chiaki-ng](https://github.com/streetpea/chiaki-ng).
Parts of the feedback code follow chiaki-ng's own stream session (AGPL-3.0).
The Linux FFmpeg is compiled against [Vulkan-Headers](https://github.com/KhronosGroup/Vulkan-Headers)
1.4.321 (Apache-2.0 OR MIT); only definitions from those headers are compiled in.
The wheel bundles native libraries, which are listed per platform with version,
licence and exact source in `locks/native-<platform>.json`. Orbit Play uses its
public registration, session, and player APIs; no PSN authorization flow is invoked.

The exact source revisions, patch and rebuilding instructions are recorded in
[`docs/NATIVE_ENGINE.md`](../docs/NATIVE_ENGINE.md). The regression uses the actual
native library without connecting to a console.

Every build copies the licence files of the installed Python packages, the
licence texts of each bundled native library (`notices/native/`) and both
inventories into the app's `notices` folder (`Orbit Play.app/Contents/Resources/notices`
on macOS, `_internal/notices` on Windows and Linux). The player runs as a worker
of the bundled executable, following [PyInstaller's runtime model](https://pyinstaller.org/en/stable/runtime-information.html).
The Qt wheels include only Qt's LGPL-3.0 text, and Qt WebEngine has no
`chrome://credits` page, so the notices of the third-party code inside Qt and Qt
WebEngine's Chromium ship as `notices/third_party/qt/qt-<version>-notices.txt`.
`tools/qt-notices.py` generates that file from the exact Qt release
([`licenses/`](licenses/)); packaging refuses a Qt version without it.
Each release also carries `orbit-play-<version>-third-party-source.tar` with the
exact source of every GPL, LGPL and AGPL component it ships; see
[dependencies](../docs/DEPENDENCIES.md).

Other installed dependencies include PyQt6/PyQt6-WebEngine (GPL/commercial),
NumPy (BSD), Pydantic (MIT), miniaudio (MIT), dualsense-py, and PySDL3. SDL3
binaries are prepared at development setup time from the PySDL3 publisher's
release. Their runtime download, version-check, and documentation-fetch features
are disabled. Dependency license files remain in the installed distributions.

The Bit Press interface and pixel Orbit O identity were developed with OpenAI
ImageGen. The separate logo, wordmark and background assets are in
`../assets/brand`; the interface uses live HTML/CSS controls and text.

Pixelify Sans, by the Pixelify Sans Project Authors, is bundled locally under
the SIL Open Font License 1.1. Its full licence is in `web/fonts/OFL.txt`.
Source: <https://github.com/google/fonts/tree/main/ofl/pixelifysans>.

The bundled `orbit-play.elf` helper is GPL-3.0-or-later. Its licence and upstream
notices are read directly from `../ps5` and copied into the app’s
`notices/third_party/orbit-play-ps5` directory. Distribute the combined Orbit Play
source archive alongside the DMG/ELF. The helper's registry and pairing references
are credited in its notices.
