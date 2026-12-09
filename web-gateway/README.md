# Orbit Web Gateway (Route A: WebRTC + Chrome WebHID)

An experimental ultra-lightweight **zero-transcode** WebRTC gateway and browser client for Orbit Play PS5 Remote Play:

- **Zero-transcode media**: `libchiaki` delivers raw PS5 H.264 Annex-B video frames + 48kHz stereo Opus packets directly into `pion/webrtc/v4` RTP tracks (<1ms gateway overhead, zero FFmpeg decoding on server).
- **Ultra-low-latency input**: Chrome sends compact 52-byte binary DualSense frames at 125Hz over an unreliable UDP DataChannel (`ordered: false, maxRetransmits: 0`).
- **Chrome WebHID DualSense driver** (inspired by [`daidr/dualsense-tester`](https://github.com/daidr/dualsense-tester)): supports DualSense USB (`0x02`) & Bluetooth (`0x31` with CRC32) buttons, sticks, 6-axis gyro/accel (with Chiaki Madgwick orientation tracking), 2-finger touchpad, dual rumble motors, RGB lightbar, and **Adaptive Triggers**. Automatically falls back to the standard Gamepad API & keyboard on unsupported browsers/mobile.

## 1. Local macOS / LAN Quick Start

```bash
cd web-gateway
./build-chiaki.sh
go build -o orbit-web-gateway .
./orbit-web-gateway -listen 127.0.0.1:8090
```

Open `http://127.0.0.1:8090` in desktop Chrome (WebHID works on `127.0.0.1` / `localhost` and HTTPS). Click **导入本机 Orbit Play 配对** to reuse your existing desktop PS5 pairing, or pair a console directly.

## 2. Self-Hosted Server / Relay Deployment (Docker)

Run alongside `orbit-link-node` (connected to your `orbit-link` server) and expose port `8090` behind Caddy/Nginx HTTPS so WebHID works from anywhere:

```bash
docker build -f web-gateway/Dockerfile -t orbit-web-gateway .
docker run -d --name orbit-web-gateway --network host \
  -e ORBIT_GATEWAY_PUBLIC_IP=<YOUR_VPS_PUBLIC_IP> \
  -v orbit-web-data:/data \
  orbit-web-gateway
```

Pair against `127.0.0.1` (the `orbit-link-node` tunnel endpoint on your server) in the web UI.
