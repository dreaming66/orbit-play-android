import { DualSenseWebDriver, CHIAKI_BTN } from './dualsense-webhid.js';

const $ = (id) => document.getElementById(id);

const driver = new DualSenseWebDriver((info) => {
  const badge = $('hid-badge');
  badge.textContent = info.mode.startsWith('webhid')
    ? `WebHID (${info.mode === 'webhid-bt' ? '蓝牙' : 'USB'}) · ${info.name}`
    : info.name;
  badge.classList.toggle('ok', info.mode.startsWith('webhid'));
});

let ws = null;
let pc = null;
let inputDC = null;
let controlDC = null;
let inputLoop = null;
let statsLoop = null;
let trigTestToggle = false;

const KEY_TO_BTN = {
  KeyW: CHIAKI_BTN.DPAD_UP,
  ArrowUp: CHIAKI_BTN.DPAD_UP,
  KeyS: CHIAKI_BTN.DPAD_DOWN,
  ArrowDown: CHIAKI_BTN.DPAD_DOWN,
  KeyA: CHIAKI_BTN.DPAD_LEFT,
  ArrowLeft: CHIAKI_BTN.DPAD_LEFT,
  KeyD: CHIAKI_BTN.DPAD_RIGHT,
  ArrowRight: CHIAKI_BTN.DPAD_RIGHT,
  Enter: CHIAKI_BTN.CROSS,
  Space: CHIAKI_BTN.CROSS,
  Escape: CHIAKI_BTN.CIRCLE,
  Backspace: CHIAKI_BTN.CIRCLE,
  KeyX: CHIAKI_BTN.SQUARE,
  KeyY: CHIAKI_BTN.TRIANGLE,
  KeyM: CHIAKI_BTN.OPTIONS,
  KeyP: CHIAKI_BTN.PS,
  KeyT: CHIAKI_BTN.TOUCHPAD,
};
const pressedKeys = new Set();
function syncKeys() {
  let mask = 0;
  for (const code of pressedKeys) mask |= KEY_TO_BTN[code] || 0;
  driver.setKeyboardMask(mask);
}
window.addEventListener('keydown', (e) => {
  if (e.target && ['INPUT', 'SELECT', 'TEXTAREA'].includes(e.target.tagName)) return;
  if (KEY_TO_BTN[e.code]) {
    pressedKeys.add(e.code);
    syncKeys();
  }
});
window.addEventListener('keyup', (e) => {
  if (pressedKeys.delete(e.code)) syncKeys();
});

function showMsg(text, isErr = false) {
  const el = $('status-msg');
  el.textContent = text;
  el.classList.toggle('err', isErr);
  el.hidden = !text;
}

async function refreshHosts() {
  const res = await fetch('/api/hosts');
  const data = await res.json();
  const sel = $('host-select');
  sel.innerHTML = '';
  const hosts = data.hosts || [];
  for (const h of hosts) {
    const opt = document.createElement('option');
    opt.value = h.id;
    opt.textContent = `${h.name} (${h.host})`;
    sel.appendChild(opt);
  }
  if (hosts.length === 0) {
    const opt = document.createElement('option');
    opt.value = '';
    opt.textContent = '暂无主机 — 请先导入或配对';
    sel.appendChild(opt);
  }
  $('btn-play').disabled = hosts.length === 0;
  $('btn-wakeup').disabled = hosts.length === 0;
}

$('btn-hid').addEventListener('click', async () => {
  try {
    await driver.requestConnect();
    showMsg('');
  } catch (e) {
    showMsg(e.message || String(e), true);
  }
});

$('btn-test-trig').addEventListener('click', () => {
  if (!driver.hidActive) {
    showMsg('请先点击右上角“连接 DualSense (WebHID)”授权手柄后再测试扳机阻尼。', true);
    return;
  }
  trigTestToggle = !trigTestToggle;
  driver.testAdaptiveTriggerEffect(trigTestToggle ? 'weapon' : 'off');
  showMsg(trigTestToggle ? '已下发武器扳机阻尼到 DualSense！再点一次可复位。' : '已复位 DualSense 自适应扳机。');
});

$('btn-theme').addEventListener('click', () => {
  const cur = document.documentElement.dataset.theme;
  document.documentElement.dataset.theme = cur === 'light' ? 'dark' : 'light';
});

$('chk-triggers').addEventListener('change', () => {
  driver.triggersEnabled = $('chk-triggers').checked;
});
$('chk-hud').addEventListener('change', () => {
  $('hud').hidden = !$('chk-hud').checked;
});

$('btn-import').addEventListener('click', async () => {
  try {
    const res = await fetch('/api/import-state', { method: 'POST', body: '{}' });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || '导入失败');
    await refreshHosts();
    showMsg(`已成功导入 ${data.imported} 台主机配对信息！`);
  } catch (e) {
    showMsg(e.message || String(e), true);
  }
});

$('pair-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  try {
    const res = await fetch('/api/pair', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        name: $('pair-name').value.trim(),
        host: $('pair-host').value.trim(),
        account_id: $('pair-account').value.trim(),
        pin: $('pair-pin').value.trim(),
        ps5: true,
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || '配对失败');
    await refreshHosts();
    showMsg('配对成功并已保存！现在可以直接点击“开始网页串流”。');
  } catch (e2) {
    showMsg(e2.message || String(e2), true);
  }
});

$('btn-wakeup').addEventListener('click', async () => {
  const hostId = $('host-select').value;
  if (!hostId) return;
  try {
    const res = await fetch('/api/wakeup', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ host_id: hostId }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || '唤醒失败');
    showMsg('已向主机发送唤醒包。');
  } catch (e) {
    showMsg(e.message || String(e), true);
  }
});

async function startStream() {
  const hostId = $('host-select').value;
  if (!hostId) return;
  stopStream();

  showMsg('');
  $('conn-state').textContent = '连接中…';
  $('setup-view').hidden = true;
  $('player-view').hidden = false;
  $('hud').hidden = !$('chk-hud').checked;
  $('hud').textContent = 'Connecting WebRTC…';

  const videoEl = $('video');
  videoEl.muted = false;

  const proto = location.protocol === 'https:' ? 'wss://' : 'ws://';
  ws = new WebSocket(`${proto}${location.host}/ws`);
  pc = new RTCPeerConnection({ iceServers: [{ urls: 'stun:stun.l.google.com:19302' }] });

  pc.addTransceiver('video', { direction: 'recvonly' });
  pc.addTransceiver('audio', { direction: 'recvonly' });

  // Unreliable UDP-like channel for high-rate DualSense input (125Hz+)
  inputDC = pc.createDataChannel('input', { ordered: false, maxRetransmits: 0 });
  inputDC.binaryType = 'arraybuffer';
  inputDC.onopen = () => {
    inputLoop = setInterval(() => {
      if (inputDC && inputDC.readyState === 'open') {
        inputDC.send(driver.encodeBinaryPacket());
      }
    }, 8); // 125 Hz low-latency polling
  };

  // Ordered channel for rumble / adaptive trigger / LED / status
  controlDC = pc.createDataChannel('control', { ordered: true });
  controlDC.binaryType = 'arraybuffer';
  controlDC.onmessage = (ev) => {
    if (ev.data instanceof ArrayBuffer) {
      driver.applyFeedbackBinary(ev.data);
      return;
    }
    try {
      const msg = JSON.parse(ev.data);
      handleEvent(msg);
    } catch (_) {}
  };

  pc.ontrack = (ev) => {
    if (ev.receiver && 'playoutDelayHint' in ev.receiver) {
      ev.receiver.playoutDelayHint = 0;
    }
    if (ev.streams && ev.streams[0]) {
      videoEl.srcObject = ev.streams[0];
      videoEl.play().catch(() => {
        videoEl.muted = true;
        videoEl.play().catch(() => {});
      });
    }
  };

  pc.onicecandidate = (ev) => {
    if (ev.candidate && ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: 'candidate', candidate: ev.candidate }));
    }
  };

  ws.onmessage = async (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.type === 'answer') {
      await pc.setRemoteDescription({ type: 'answer', sdp: msg.sdp });
    } else if (msg.type === 'candidate' && msg.candidate) {
      await pc.addIceCandidate(msg.candidate);
    } else {
      handleEvent(msg);
    }
  };

  ws.onopen = async () => {
    const [w, h] = $('res-select').value.split('x').map(Number);
    const fps = Number($('fps-select').value);
    const bitrate = Number($('bitrate-input').value) * 1000;
    const offer = await pc.createOffer();
    await pc.setLocalDescription(offer);
    ws.send(JSON.stringify({
      type: 'offer',
      sdp: offer.sdp,
      host_id: hostId,
      route: $('route-select') ? $('route-select').value : 'auto',
      width: w,
      height: h,
      fps,
      bitrate,
      codec: 'h264',
    }));
  };

  let prevBytes = 0;
  let prevAt = performance.now();
  statsLoop = setInterval(async () => {
    if (!pc || pc.connectionState === 'closed') return;
    const stats = await pc.getStats();
    let fps = 0, jitterMs = 0, lost = 0, bytes = 0, rttMs = 0;
    stats.forEach((r) => {
      if (r.type === 'inbound-rtp' && r.kind === 'video') {
        fps = r.framesPerSecond || 0;
        jitterMs = (r.jitter || 0) * 1000;
        lost = r.packetsLost || 0;
        bytes = r.bytesReceived || 0;
      }
      if (r.type === 'candidate-pair' && r.state === 'succeeded') {
        rttMs = (r.currentRoundTripTime || 0) * 1000;
      }
    });
    const now = performance.now();
    const dt = (now - prevAt) / 1000;
    const mbps = prevBytes && dt > 0 ? (((bytes - prevBytes) * 8) / dt / 1e6).toFixed(1) : '0.0';
    prevBytes = bytes;
    prevAt = now;
    $('hud').textContent = `${Math.round(fps)} FPS · ${mbps} Mbps · RTT ${rttMs.toFixed(0)} ms · Jitter ${jitterMs.toFixed(1)} ms · Lost ${lost}`;
  }, 1000);
}

function handleEvent(msg) {
  if (msg.type === 'progress') {
    $('hud').textContent = msg.msg || 'Connecting…';
    $('conn-state').textContent = msg.msg || '连接中…';
  } else if (msg.type === 'connected') {
    $('conn-state').textContent = '串流中';
    $('conn-state').classList.add('ok');
  } else if (msg.type === 'pin_required') {
    $('pin-bar').hidden = false;
  } else if (msg.type === 'quit' || msg.type === 'error') {
    const errText = msg.msg || '串流已结束';
    stopStream();
    showMsg(errText, true);
  }
}

function stopStream() {
  if (inputLoop) { clearInterval(inputLoop); inputLoop = null; }
  if (statsLoop) { clearInterval(statsLoop); statsLoop = null; }
  if (ws) {
    try { ws.send(JSON.stringify({ type: 'stop' })); } catch (_) {}
    ws.close();
    ws = null;
  }
  if (pc) { pc.close(); pc = null; }
  inputDC = null;
  controlDC = null;
  $('video').srcObject = null;
  $('pin-bar').hidden = true;
  $('player-view').hidden = true;
  $('setup-view').hidden = false;
  $('conn-state').textContent = '未连接';
  $('conn-state').classList.remove('ok');
}

$('btn-play').addEventListener('click', startStream);
$('btn-stop').addEventListener('click', stopStream);
$('btn-unmute').addEventListener('click', () => {
  const v = $('video');
  v.muted = !v.muted;
  $('btn-unmute').textContent = v.muted ? '开启声音' : '静音';
});
$('btn-idr').addEventListener('click', () => {
  if (controlDC && controlDC.readyState === 'open') {
    controlDC.send(JSON.stringify({ type: 'idr' }));
  }
});
$('btn-fullscreen').addEventListener('click', () => {
  if (!document.fullscreenElement) $('stage').requestFullscreen().catch(() => {});
  else document.exitFullscreen().catch(() => {});
});
$('btn-send-pin').addEventListener('click', () => {
  const pin = $('login-pin').value.trim();
  if (pin && ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify({ type: 'pin', pin }));
    $('pin-bar').hidden = true;
  }
});

driver.reconnectGranted().catch(() => {});
refreshHosts().catch(() => {});
