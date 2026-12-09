# Orbit Play (Android & macOS)

> PlayStation 5 / PlayStation 4 远程游玩增强版客户端（包含 **Android** 与 **macOS** 桌面端），基于上游 **Orbit Play**、`Orbit Link`、`chiaki-ng` 与 `chiaki-py` 构建，重点优化了跨网穿透（Orbit Link）丢包卡顿、冷启动一键直连、追帧与低延迟停止、手柄触控板/自适应扳机映射，以及完整中文翻译。

---

## 目录结构

| 目录 / 文件 | 说明 |
| --- | --- |
| `app/` | Android 客户端（Kotlin UI/Service、JNI 音视频桥接、`AMediaCodec` / `Oboe`、DualSense USB/蓝牙控制器支持） |
| `macos/` | macOS 桌面客户端（源自上游 `orbit-play` v0.8.1，Python 3.14 + 原生 Swift `WKWebView` 壳 + Apple `Metal` 零拷贝渲染 + PyQt6 + 补丁版 `chiaki-py`） |
| `native-link/` | Orbit Link Rust 用户态加密隧道工作区（`link-core`、`link-proto`、`link-node`、`link-android`、`link-server` 等） |
| `third-party/chiaki-ng/` | Android 端内嵌的 `chiaki-ng` C/C++ 核心串流库 |
| `THIRD_PARTY_NOTICES.md` | 上游项目来源、修改清单与第三方开源许可声明 |
| `LICENSE` | 仓库合并分发协议（GNU AGPL v3.0） |

---

## 与上游项目的主要区别

本仓库基于以下上游开源项目整合与增强：
- **Orbit Play / Orbit Link**：<https://github.com/saawant12/orbit-play-ps5>（v0.8.1）、<https://github.com/saawant12/orbit-link>
- **chiaki-ng**：<https://github.com/streetpea/chiaki-ng>
- **chiaki-py**：<https://github.com/Rothen/chiaki-py>

相比上游原版，本仓库的核心改动如下：

### 1. 跨网穿透（Orbit Link `127.0.0.1`）防丢包与流畅度优化
- **Senkusha 协商与回退 MTU 上限限制（1180）**：
  - 上游 `chiaki-ng` 默认探测及回退 MTU 为 `1454`，而 `native-link` 内置用户态 `smoltcp` 隧道接口 MTU 为 `1280` 且原配置仅含 4 个 IPv4 分片重组槽（`reassembly-buffer-count-4`），高码率串流时极易引发 UDP 分片丢包。
  - **Android 端**（`third-party/chiaki-ng/` 与 `app/src/main/cpp/chiaki-jni.c`）及 **macOS 端**（[macos/patches/chiaki-ng-0c4a45df-orbitplay.patch](macos/patches/chiaki-ng-0c4a45df-orbitplay.patch)）：在连接 `127.0.0.1` / `::1`（Orbit Link 本地转发）时，自动将 `mtu_max` 限制为 `1180`，并将 Takion AV 乱序重排窗口 `av_reorder_timeout_us` 放宽至 `36000` μs（36 ms），避免公网抖动导致画面提前丢包花屏。
- **提升 `smoltcp` 分片重组缓冲**：将 [native-link/crates/link-core/Cargo.toml](native-link/crates/link-core/Cargo.toml) 的 `reassembly-buffer-count-4` 升级为 `reassembly-buffer-count-32`，提高突发分片包处理能力。

### 2. 冷启动一键直连与会话租约恢复（Android & macOS）
- **首页直接点击“开始游玩”**：上游版冷启动时因尚未查找主机，直接点击“开始游玩”会报错或跳回主机设置页；增强后只要本地已存在配对信息（`registration` / `paired`），点击“开始游玩”会自动完成局域网或 Orbit Link 探测与发现（`find` / `find_away`），直接发起串流。
- **持久化会话租约（`active_session_proof`）**：在开始串流前记录当前会话 proof 与主机地址；若此前 App 异常退出或被强杀，下次重连会在请求 `/v1/session` 前先发送 `/v1/session/end` 清理残留租约。
- **`busy` / `link_busy` 自动重试与 `find_away` 超时修复**：`/v1/session` 审核与建连遇到 helper 忙状态时最长等待 20 秒重试，遇到过期状态自动复核一次；`find_away()` 重置 `helper.timeout = 6` 并确保完成转发与隧道重试，避免受此前 2 秒局域网探测超时连累。

### 3. 极致的轻量化、零拷贝与低延迟性能优化（Android + macOS + Rust）
- **macOS 原生轻量重构（安装包 524 MB -> 152 MB，支持 10-bit EDR/HDR）**：
  - **原生 `WKWebView` 替代 Chromium/QtWebEngine**：用原生 Swift 编写的 `OrbitPlayWeb`（`111 KB`）取代近 `285 MB` 的 `QtWebEngineCore` 及 `QtQuick`/`QtQml`/`QtPdf` 等冗余依赖，保留独立受限浏览器窗口与 `.json`/`.elf` 下载能力，应用体积缩减约 **71%**（**524 MB -> 152 MB**）。
  - **VideoToolbox -> Metal 零拷贝直出（SDR NV12 + HDR P010）**：通过 [orbit_metal.mm](macos/native_macos/orbit_metal.mm) 与补丁版 `chiaki-py` 直接从 `AV_PIX_FMT_VIDEOTOOLBOX` 提取 `CVPixelBufferRef` 零拷贝绑定到 `MTLTexture` 并由 Metal Shader 完成色彩转换与 `CAMetalLayer` EDR（Extended Dynamic Range）输出，彻底消除原版 `CPU -> RGB24 -> QImage -> QPainter` 四次内存拷贝与像素格式转换，同时在 macOS 端正式解锁 `H.265 HDR 10-bit`（`hevc_hdr`）。
  - **macOS Helper 长连接复用**：[macos/orbit_play/helper.py](macos/orbit_play/helper.py) 启用 HTTP/1.1 Keep-Alive 与 `TCP_NODELAY`，避免状态轮询反复经历 TCP 握手开销。
- **Android 极致轻量化与零分配控制管线（Debug 53 MB -> 分包 24 MB，Release arm64 仅 17 MB）**：
  - **ABI 分包与 R8 极致裁剪**：[app/build.gradle](app/build.gradle) 开启 per-ABI Split（`arm64-v8a` / `armeabi-v7a` / `x86_64` + `universalApk`）与 Release `minifyEnabled` + `shrinkResources`，Release `arm64-v8a` APK 仅 **17 MB**。
  - **高频手柄输入零堆分配**：[BluetoothControllerManager.kt](app/src/main/java/dev/orbitplay/android/input/BluetoothControllerManager.kt)、[DualSenseUsbManager.kt](app/src/main/java/dev/orbitplay/android/input/DualSenseUsbManager.kt) 与 [StreamActivity.kt](app/src/main/java/dev/orbitplay/android/ui/StreamActivity.kt) 在高频控制帧路径复用 `ControllerState` / `ControllerTouch` 与 USB 输出缓冲区，仅在存在 UI 订阅时更新快照，大幅降低 GC 抖动。
  - **Android Helper HTTP Keep-Alive**：[HelperClient.kt](app/src/main/java/dev/orbitplay/android/protocol/HelperClient.kt) 复用 TCP 长连接、启用 `TCP_NODELAY` 与 8 KB 缓冲读取，并在空闲连接失效时自动透明重试。
- **Rust `native-link` 热路径包池复用**：
  - [native-link/crates/link-core/src/node/](native-link/crates/link-core/src/node/) 为 `QueueDevice`、`Stack::ingest` 与 `Engine::transmit` 增加有界收发包缓冲池（`rx_pool`/`tx_pool`），消除串流转发循环中高频 `Vec<u8>` 反复堆分配。

### 4. 追帧解码与干净退出（Android & macOS）
- **Android 视频追帧与音视频防残留**：
  - `video-decoder.c`：当网络抖动造成编码帧积压后恢复时，按追帧策略主动跳过陈旧已解码帧（`drain` 到最新帧），避免画面出现“快进补帧”式的加速回放。
  - `audio-output.cpp` & `chiaki-jni.c`：增加 `Oboe` 积压裁剪及 `stop` 时立即停止音频输出与 `AMediaCodec` 解码线程的保护，彻底解决关闭串流后后台仍在继续播放声音的问题。
- **Android 控制器与触控体验增强**：
  - 完善 DualSense 自适应扳机参数、USB/蓝牙手柄映射与体感，以及在投屏界面将触控板/指针事件直接透传至 PS5 触控板输入。
  - **macOS & Android 双端均已支持 `H.265 HDR 10-bit`**：macOS 端由原生 Metal 10-bit P010 + EDR 渲染管线驱动，Android 端由 `AMediaCodec` 10-bit 硬件解码直出。

### 5. 完整中文翻译与单仓库构建整合
- **完整简繁中文本地化**：补全了上游 `i18n/zh-Hans.json` 与 `i18n/zh-Hant.json` 中大量缺失与未汉化的界面/错误/设置词条，并同步应用到 Android 与 macOS 端（macOS 词条已扩展至 831 条）。
- **Android + macOS + Rust 同仓协同**：[macos/](macos/) 的打包与开发脚本已适配当前仓库结构，直接复用根目录下同一个 `native-link/` 编译产出的 `orbit-link-node` 以及 `app/src/main/assets/orbit-play.elf`（PS5 Helper）。
- **隐私清理**：仓库内不包含任何个人服务器域名/IP、个人主机 IP、Token 或配对密钥，运行时按需由用户在“主机设置”界面自行填写。

---

## 构建说明

### Android 端

**环境要求：**
- Android Studio / Android SDK（`compileSdk 36`、`targetSdk 35`、`minSdk 26`）
- Android NDK `27.2.12479018`、CMake `3.22.1+`、JDK 17 或 21
- Python 3（需安装 `protobuf` 供 `nanopb` 构建使用）
- *（可选）* 如需从 `native-link/` 重编 `app/src/main/cpp/prebuilt/*/liborbit_link_android.a`，需 Rust `1.85+` 与 `cargo-ndk`

**构建命令：**
1. 在仓库根目录创建 `local.properties`（已被 `.gitignore` 忽略）：
   ```properties
   sdk.dir=/path/to/Android/sdk
   cmake.dir=/path/to/cmake-prefix
   ```
2. 构建拆分架构 APK（Debug / Release）并运行单元测试：
   ```sh
   ./gradlew assembleDebug assembleRelease testDebugUnitTest
   ```

### macOS 端（`macos/`）

**环境要求（Apple Silicon / macOS 15+）：**
- Xcode（含完整 SDK 头文件）及 Command Line Tools
- Homebrew 依赖：
  ```sh
  brew install python@3.14 cmake ninja pkgconf openssl@3 opus json-c little-cms2 protobuf fmt miniupnpc libevent speexdsp hidapi fftw vulkan-headers vulkan-loader
  ```
- Rust 工具链（`cargo`，用于编译 `native-link` 中的 `orbit-link-node`）

**构建步骤：**
```sh
# 1. 编译 Orbit Link 本机节点 (orbit-link-node)
cd native-link
MACOSX_DEPLOYMENT_TARGET=15.0 cargo build --release -p link-node
cd ..

# 2. 初始化 macOS Python 虚拟环境、SDL3 控制器运行时及打补丁后的 chiaki-py 原生引擎
cd macos
/opt/homebrew/bin/python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt -r requirements-build.txt
.venv/bin/python tools/setup-controller.py
.venv/bin/python tools/setup-engine.py

# 3. 运行单元测试与打包验证 (生成 dist/macos-arm64/Orbit Play.app)
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python tools/package.py --helper ../app/src/main/assets/orbit-play.elf
```

---

## 开源协议与致谢

本仓库严格遵循上游各组件协议并保留完整版权及许可文件：
- **chiaki-ng**（`third-party/chiaki-ng/`、`app/src/main/cpp/`、`macos/patches/chiaki-ng-0c4a45df-orbitplay.patch`）：`AGPL-3.0-only`（含 OpenSSL 链接例外 `LicenseRef-AGPL-3.0-only-OpenSSL`）
- **chiaki-py**（`macos/locks/engine.json`、`macos/patches/chiaki-py-0.3.3-orbitplay.patch`）：`AGPL-3.0-only`
- **Orbit Play PS5** / **Orbit Link**（`macos/`、`native-link/`、`app/src/main/assets/orbit-play.elf`）：桌面端 `AGPL-3.0-only`；`native-link` 客户端/核心库与 PS5 helper `GPL-3.0-or-later`；`link-server` `AGPL-3.0-or-later`
- **Google Oboe**（`app/src/main/cpp/oboe/`）：`Apache-2.0`

整体仓库按 **GNU Affero General Public License v3.0 (AGPL-3.0)** 分发，详情请参阅 [LICENSE](LICENSE)、[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) 与 [macos/THIRD_PARTY_NOTICES.md](macos/THIRD_PARTY_NOTICES.md)。
