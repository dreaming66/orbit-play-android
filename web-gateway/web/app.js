import { DualSenseWebDriver, CHIAKI_BTN } from './dualsense-webhid.js';

const $ = (id) => document.getElementById(id);

const driver = new DualSenseWebDriver((info) => {
  const badge = $('hid-badge');
  if (info.mode.startsWith('webhid')) {
    badge.textContent = `WebHID ${info.mode === 'webhid-bt' ? '蓝牙' : 'USB'} · ${info.name}`;
    badge.classList.add('ok');
    $('ctrl-subtitle').textContent = '已启用原生物理手柄反馈（自适应扳机 / 6轴陀螺仪 / 双指触摸板）。';
  } else {
    badge.textContent = info.name;
    badge.classList.remove('ok');
    $('batt-pill').hidden = true;
    $('ctrl-subtitle').textContent = '连接 Chrome WebHID 后可直驱自适应扳机与 6 轴体感。';
  }
});

driver.onTelemetry = (s, battPct, charging) => {
  if ($('bar-l2')) $('bar-l2').style.transform = `scaleX(${(s.l2 / 255).toFixed(3)})`;
  if ($('bar-r2')) $('bar-r2').style.transform = `scaleX(${(s.r2 / 255).toFixed(3)})`;
  if ($('dot-l')) {
    $('dot-l').style.left = `${50 + (s.lx / 32767) * 38}%`;
    $('dot-l').style.top = `${50 + (s.ly / 32767) * 38}%`;
  }
  if ($('dot-r')) {
    $('dot-r').style.left = `${50 + (s.rx / 32767) * 38}%`;
    $('dot-r').style.top = `${50 + (s.ry / 32767) * 38}%`;
  }
  if ($('dot-touch')) {
    const active = s.t0Id >= 0;
    $('dot-touch').hidden = !active;
    if (active) {
      $('dot-touch').style.left = `${Math.min(100, Math.max(0, (s.t0X / 1920) * 100))}%`;
      $('dot-touch').style.top = `${Math.min(100, Math.max(0, (s.t0Y / 1080) * 100))}%`;
    }
  }
  if ($('batt-pill') && battPct !== null) {
    $('batt-pill').hidden = false;
    $('batt-pill').textContent = `${battPct}%${charging ? ' +' : ''}`;
  }
};

let ws = null;
let pc = null;
let inputDC = null;
let controlDC = null;
let inputLoop = null;
let statsLoop = null;
let idleTimer = null;
let selectedRes = '1280x720';
let selectedFPS = 60;

// Theme persistence
function applyTheme(theme) {
  const mode = theme === 'light' ? 'light' : 'dark';
  document.documentElement.dataset.theme = mode;
  localStorage.setItem('orbit-web-theme', mode);
  const meta = $('meta-theme');
  if (meta) meta.content = mode === 'light' ? '#F4F6FA' : '#080B12';
}
applyTheme(localStorage.getItem('orbit-web-theme') || 'dark');
$('btn-theme').addEventListener('click', () => {
  applyTheme(document.documentElement.dataset.theme === 'light' ? 'dark' : 'light');
});

// Secure Context hint for remote non-HTTPS access
if (window.location.protocol !== 'https:' && !['127.0.0.1', 'localhost'].includes(window.location.hostname)) {
  $('https-banner').hidden = false;
}

function showMsg(text, isErr = false) {
  const el = $('status-msg');
  el.textContent = text;
  el.classList.toggle('err', isErr);
  el.hidden = !text;
}

// Keyboard mapping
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
  if (!$('player-view').hidden && e.code === 'KeyF') {
    e.preventDefault();
    $('btn-fullscreen').click();
    return;
  }
  if (!$('player-view').hidden && e.code === 'KeyH') {
    e.preventDefault();
    $('btn-hud-toggle').click();
    return;
  }
  if (KEY_TO_BTN[e.code]) {
    pressedKeys.add(e.code);
    syncKeys();
  }
});
window.addEventListener('keyup', (e) => {
  if (pressedKeys.delete(e.code)) syncKeys();
});

// Segmented controls
$('res-group').addEventListener('click', (e) => {
  const btn = e.target.closest('.seg-btn');
  if (!btn) return;
  selectedRes = btn.dataset.res;
  $('res-group').querySelectorAll('.seg-btn').forEach((b) => b.classList.toggle('active', b === btn));
});
$('fps-group').addEventListener('click', (e) => {
  const btn = e.target.closest('.seg-btn');
  if (!btn) return;
  selectedFPS = Number(btn.dataset.fps);
  $('fps-group').querySelectorAll('.seg-btn').forEach((b) => b.classList.toggle('active', b === btn));
});
$('rumble-group').addEventListener('click', (e) => {
  const btn = e.target.closest('.seg-btn');
  if (!btn) return;
  driver.rumbleScale = Number(btn.dataset.rumble);
  $('rumble-group').querySelectorAll('.seg-btn').forEach((b) => b.classList.toggle('active', b === btn));
});
$('bitrate-range').addEventListener('input', () => {
  $('bitrate-readout').textContent = `${$('bitrate-range').value} Mbps`;
});

// API helper handling 401 -> login view
async function apiFetch(url, opts = {}) {
  const res = await fetch(url, opts);
  if (res.status === 401) {
    stopStream();
    $('app-shell').hidden = true;
    $('login-view').hidden = false;
    throw new Error('会话已过期，请重新输入访问密码');
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `请求失败 (${res.status})`);
  return data;
}

async function initAuthAndLoad() {
  const status = await fetch('/api/auth/status').then((r) => r.json()).catch(() => ({ auth_required: false, authenticated: true }));
  $('btn-logout').hidden = !status.auth_required;
  if (status.auth_required && !status.authenticated) {
    $('app-shell').hidden = true;
    $('login-view').hidden = false;
    return;
  }
  $('login-view').hidden = true;
  $('app-shell').hidden = false;
  await Promise.all([refreshHosts(), refreshLinkStatus()]);
  driver.reconnectGranted().catch(() => {});
}

$('btn-pw-toggle').addEventListener('click', () => {
  const inp = $('login-password');
  inp.type = inp.type === 'password' ? 'text' : 'password';
});

$('login-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const errEl = $('login-error');
  errEl.hidden = true;
  $('btn-login').disabled = true;
  try {
    const res = await fetch('/api/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        password: $('login-password').value,
        remember: $('login-remember').checked,
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || '密码验证失败');
    $('login-password').value = '';
    await initAuthAndLoad();
  } catch (err) {
    errEl.textContent = err.message;
    errEl.hidden = false;
  } finally {
    $('btn-login').disabled = false;
  }
});

$('btn-logout').addEventListener('click', async () => {
  stopStream();
  await fetch('/api/logout', { method: 'POST' });
  await initAuthAndLoad();
});

async function refreshHosts() {
  const data = await apiFetch('/api/hosts');
  const hosts = data.hosts || [];
  const sel = $('host-select');
  sel.innerHTML = '';
  const list = $('console-list');
  list.innerHTML = '';

  for (const h of hosts) {
    const opt = document.createElement('option');
    opt.value = h.id;
    opt.textContent = `${h.name} (${h.host})`;
    sel.appendChild(opt);

    const li = document.createElement('li');
    li.className = 'console-item';
    const info = document.createElement('span');
    info.textContent = `${h.name} · ${h.host}${h.has_link ? ' · Orbit Link' : ''}`;
    const delBtn = document.createElement('button');
    delBtn.type = 'button';
    delBtn.className = 'btn ghost sm';
    delBtn.textContent = '移除';
    delBtn.addEventListener('click', async () => {
      await apiFetch(`/api/hosts?id=${encodeURIComponent(h.id)}`, { method: 'DELETE' });
      await refreshHosts();
    });
    li.append(info, delBtn);
    list.appendChild(li);
  }
  if (hosts.length === 0) {
    const opt = document.createElement('option');
    opt.value = '';
    opt.textContent = '暂无主机 — 请先配对或导入';
    sel.appendChild(opt);
  }
  $('btn-play').disabled = hosts.length === 0;
  $('btn-wakeup').disabled = hosts.length === 0;
}

async function refreshLinkStatus() {
  try {
    const data = await apiFetch('/api/link/status');
    const pill = $('tunnel-badge');
    if (!data.available) {
      pill.textContent = '仅内网模式';
      pill.classList.remove('ok');
      return;
    }
    const st = data.status || {};
    const ps5 = (st.peers || []).find((p) => p.kind === 'ps5');
    if (ps5 && ps5.online) {
      pill.textContent = `PS5 在线 (${ps5.path === 'direct' ? 'P2P' : ps5.path === 'relay' ? '中继已连' : '已握手'})`;
      pill.classList.add('ok');
    } else if (st.configured) {
      pill.textContent = 'Orbit Link 已就绪';
      pill.classList.remove('ok');
    } else {
      pill.textContent = 'Orbit Link 未加入';
      pill.classList.remove('ok');
    }
  } catch (_) {}
}

$('btn-hid').addEventListener('click', async () => {
  try {
    await driver.requestConnect();
    showMsg('');
  } catch (e) {
    showMsg(e.message || String(e), true);
  }
});

$('btn-trig-weapon').addEventListener('click', () => {
  if (!driver.hidActive) return showMsg('请先点击右上角“连接 DualSense”授权手柄。', true);
  driver.testAdaptiveTriggerEffect('weapon');
  showMsg('已下发武器阻力反馈到 R2 / L2。');
});
$('btn-trig-pulse').addEventListener('click', () => {
  if (!driver.hidActive) return showMsg('请先点击右上角“连接 DualSense”授权手柄。', true);
  driver.testAdaptiveTriggerEffect('pulse');
  showMsg('已下发自动步枪脉冲振动反馈。');
});
$('btn-trig-off').addEventListener('click', () => {
  if (!driver.hidActive) return showMsg('请先点击右上角“连接 DualSense”授权手柄。', true);
  driver.testAdaptiveTriggerEffect('off');
  showMsg('已复位自适应扳机。');
});

$('chk-triggers').addEventListener('change', () => {
  driver.triggersEnabled = $('chk-triggers').checked;
});
$('chk-hud').addEventListener('change', () => {
  $('hud').hidden = !$('chk-hud').checked;
});

$('btn-import').addEventListener('click', async () => {
  try {
    const data = await apiFetch('/api/import-state', { method: 'POST', body: '{}' });
    await refreshHosts();
    await refreshLinkStatus();
    showMsg(`已导入 ${data.imported} 条主机配对信息。`);
  } catch (e) {
    showMsg(e.message || String(e), true);
  }
});

$('pair-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  try {
    await apiFetch('/api/pair', {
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
    await refreshHosts();
    showMsg('主机配对成功并已保存。');
  } catch (e2) {
    showMsg(e2.message || String(e2), true);
  }
});

$('link-join-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  try {
    await apiFetch('/api/link/join', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        server: $('link-server').value.trim(),
        code: $('link-code').value.trim(),
      }),
    });
    await refreshLinkStatus();
    showMsg('已加入 PS5 的 Orbit Link 远程网络。');
  } catch (e2) {
    showMsg(e2.message || String(e2), true);
  }
});

$('btn-wakeup').addEventListener('click', async () => {
  const hostId = $('host-select').value;
  if (!hostId) return;
  try {
    await apiFetch('/api/wakeup', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ host_id: hostId }),
    });
    showMsg('已发送局域网唤醒包。');
  } catch (e) {
    showMsg(e.message || String(e), true);
  }
});

function bumpStageActivity() {
  const st = $('stage');
  st.classList.remove('idle');
  if (idleTimer) clearTimeout(idleTimer);
  idleTimer = setTimeout(() => st.classList.add('idle'), 2600);
}
$('stage').addEventListener('mousemove', bumpStageActivity);
$('stage').addEventListener('touchstart', bumpStageActivity, { passive: true });

async function startStream() {
  const hostId = $('host-select').value;
  if (!hostId) return;
  stopStream();

  showMsg('');
  $('conn-badge').textContent = '建立隧道…';
  $('dashboard-view').hidden = true;
  $('player-view').hidden = false;
  $('hud').hidden = !$('chk-hud').checked;
  $('hud').textContent = 'Connecting…';
  bumpStageActivity();

  const videoEl = $('video');
  videoEl.muted = false;
  videoEl.volume = Number($('vol-slider').value);

  const proto = location.protocol === 'https:' ? 'wss://' : 'ws://';
  ws = new WebSocket(`${proto}${location.host}/ws`);
  pc = new RTCPeerConnection({ iceServers: [{ urls: 'stun:stun.l.google.com:19302' }] });

  pc.addTransceiver('video', { direction: 'recvonly' });
  pc.addTransceiver('audio', { direction: 'recvonly' });

  inputDC = pc.createDataChannel('input', { ordered: false, maxRetransmits: 0 });
  inputDC.binaryType = 'arraybuffer';
  inputDC.onopen = () => {
    inputLoop = setInterval(() => {
      if (inputDC && inputDC.readyState === 'open') {
        inputDC.send(driver.encodeBinaryPacket());
      }
    }, 8);
  };

  controlDC = pc.createDataChannel('control', { ordered: true });
  controlDC.binaryType = 'arraybuffer';
  controlDC.onmessage = (ev) => {
    if (ev.data instanceof ArrayBuffer) {
      driver.applyFeedbackBinary(ev.data);
      return;
    }
    try {
      handleEvent(JSON.parse(ev.data));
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
        $('btn-unmute').textContent = '开启声音';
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
    const [w, h] = selectedRes.split('x').map(Number);
    const bitrate = Number($('bitrate-range').value) * 1000;
    const offer = await pc.createOffer();
    await pc.setLocalDescription(offer);
    ws.send(JSON.stringify({
      type: 'offer',
      sdp: offer.sdp,
      host_id: hostId,
      route: $('route-select').value,
      width: w,
      height: h,
      fps: selectedFPS,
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
    $('conn-badge').textContent = msg.msg || '连接中…';
  } else if (msg.type === 'connected') {
    $('conn-badge').textContent = '串流中';
    $('conn-badge').classList.add('ok');
    $('btn-unmute').textContent = $('video').muted ? '开启声音' : '静音';
  } else if (msg.type === 'pin_required') {
    $('pin-modal').hidden = false;
  } else if (msg.type === 'quit' || msg.type === 'error') {
    const errText = msg.msg || '串流已结束';
    stopStream();
    showMsg(errText, true);
  }
}

function stopStream() {
  if (inputLoop) { clearInterval(inputLoop); inputLoop = null; }
  if (statsLoop) { clearInterval(statsLoop); statsLoop = null; }
  if (idleTimer) { clearTimeout(idleTimer); idleTimer = null; }
  if (ws) {
    try { ws.send(JSON.stringify({ type: 'stop' })); } catch (_) {}
    ws.close();
    ws = null;
  }
  if (pc) { pc.close(); pc = null; }
  inputDC = null;
  controlDC = null;
  $('video').srcObject = null;
  $('pin-modal').hidden = true;
  $('player-view').hidden = true;
  $('dashboard-view').hidden = false;
  $('conn-badge').textContent = '待命';
  $('conn-badge').classList.remove('ok');
}

$('btn-play').addEventListener('click', startStream);
$('btn-stop').addEventListener('click', stopStream);
$('btn-unmute').addEventListener('click', () => {
  const v = $('video');
  v.muted = !v.muted;
  $('btn-unmute').textContent = v.muted ? '开启声音' : '静音';
});
$('vol-slider').addEventListener('input', () => {
  const v = $('video');
  v.volume = Number($('vol-slider').value);
  v.muted = v.volume === 0;
  $('btn-unmute').textContent = v.muted ? '开启声音' : '静音';
});
$('btn-fit').addEventListener('click', () => {
  const v = $('video');
  const fill = v.classList.toggle('fill');
  $('btn-fit').textContent = fill ? '铺满' : '适应';
});
$('btn-ps').addEventListener('click', () => {
  driver.setKeyboardMask(CHIAKI_BTN.PS);
  setTimeout(() => driver.setKeyboardMask(0), 120);
});
$('btn-idr').addEventListener('click', () => {
  if (controlDC && controlDC.readyState === 'open') {
    controlDC.send(JSON.stringify({ type: 'idr' }));
  }
});
$('btn-hud-toggle').addEventListener('click', () => {
  $('chk-hud').checked = !$('chk-hud').checked;
  $('hud').hidden = !$('chk-hud').checked;
});
$('btn-fullscreen').addEventListener('click', () => {
  if (!document.fullscreenElement) $('stage').requestFullscreen().catch(() => {});
  else document.exitFullscreen().catch(() => {});
});
$('btn-send-pin').addEventListener('click', () => {
  const pin = $('login-pin').value.trim();
  if (pin && ws && ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify({ type: 'pin', pin }));
    $('pin-modal').hidden = true;
  }
});

initAuthAndLoad();
