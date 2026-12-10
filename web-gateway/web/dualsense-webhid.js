// Sony DualSense (0x0CE6) & DualSense Edge (0x0DF2) WebHID + Gamepad API fallback driver.
// Supports USB (Report 0x01/0x02) & Bluetooth (Report 0x31 with Sony CRC32) inspired by dualsense-tester.

export const CHIAKI_BTN = {
  CROSS: 1 << 0,
  CIRCLE: 1 << 1,
  SQUARE: 1 << 2,
  TRIANGLE: 1 << 3,
  DPAD_LEFT: 1 << 4,
  DPAD_RIGHT: 1 << 5,
  DPAD_UP: 1 << 6,
  DPAD_DOWN: 1 << 7,
  L1: 1 << 8,
  R1: 1 << 9,
  L3: 1 << 10,
  R3: 1 << 11,
  OPTIONS: 1 << 12,
  SHARE: 1 << 13,
  TOUCHPAD: 1 << 14,
  PS: 1 << 15,
};

const DPAD_HAT_TO_MASK = [
  CHIAKI_BTN.DPAD_UP,
  CHIAKI_BTN.DPAD_UP | CHIAKI_BTN.DPAD_RIGHT,
  CHIAKI_BTN.DPAD_RIGHT,
  CHIAKI_BTN.DPAD_RIGHT | CHIAKI_BTN.DPAD_DOWN,
  CHIAKI_BTN.DPAD_DOWN,
  CHIAKI_BTN.DPAD_DOWN | CHIAKI_BTN.DPAD_LEFT,
  CHIAKI_BTN.DPAD_LEFT,
  CHIAKI_BTN.DPAD_LEFT | CHIAKI_BTN.DPAD_UP,
];

const CRC32_TABLE = (() => {
  const t = new Uint32Array(256);
  for (let i = 0; i < 256; i++) {
    let c = i;
    for (let k = 0; k < 8; k++) c = (c & 1) ? (0xedb88320 ^ (c >>> 1)) : (c >>> 1);
    t[i] = c >>> 0;
  }
  return t;
})();

function crc32DualSenseBT(prefixBytes, payloadBytes, len) {
  let c = 0xffffffff;
  for (let i = 0; i < prefixBytes.length; i++) {
    c = CRC32_TABLE[(c ^ prefixBytes[i]) & 0xff] ^ (c >>> 8);
  }
  for (let i = 0; i < len; i++) {
    c = CRC32_TABLE[(c ^ payloadBytes[i]) & 0xff] ^ (c >>> 8);
  }
  return (c ^ 0xffffffff) >>> 0;
}

const u8ToAxis16 = (v) => Math.max(-32768, Math.min(32767, Math.round(((v - 128) / 127.5) * 32767)));
const fToAxis16 = (v) => Math.max(-32768, Math.min(32767, Math.round(v * 32767)));
const s16LE = (dv, off) => dv.getInt16(off, true);

export class DualSenseWebDriver {
  constructor(onStatusChange) {
    this.onStatusChange = onStatusChange || (() => {});
    this.device = null;
    this.isBluetooth = false;
    this.hidActive = false;

    this.state = {
      buttons: 0,
      l2: 0,
      r2: 0,
      lx: 0,
      ly: 0,
      rx: 0,
      ry: 0,
      t0Id: -1,
      t0X: 0,
      t0Y: 0,
      t1Id: -1,
      t1X: 0,
      t1Y: 0,
      gx: 0,
      gy: 0,
      gz: 0,
      ax: 0,
      ay: 0,
      az: 1,
    };

    // Output feedback state
    this.rumbleLeft = 0;
    this.rumbleRight = 0;
    this.trigLeftType = 0x05;
    this.trigRightType = 0x05;
    this.trigLeftData = new Uint8Array(10);
    this.trigRightData = new Uint8Array(10);
    this.ledR = 0;
    this.ledG = 90;
    this.ledB = 255;
    this.playerIndex = 1;
    this.triggersEnabled = true;
    this.rumbleScale = 1.0;
    this.batteryPct = null;
    this.batteryCharging = false;
    this.onTelemetry = null;

    this._btSeq = 0;
    this._outputQueued = false;
    this._packetBuf = new ArrayBuffer(52);
    this._packetView = new DataView(this._packetBuf);
    this._keyState = 0;

    this._onInputReport = this._onInputReport.bind(this);
    if ('hid' in navigator) {
      navigator.hid.addEventListener('disconnect', (ev) => {
        if (this.device && ev.device === this.device) {
          this.detach();
        }
      });
    }
  }

  static supportsWebHID() {
    return typeof navigator !== 'undefined' && 'hid' in navigator;
  }

  async reconnectGranted() {
    if (!DualSenseWebDriver.supportsWebHID()) return false;
    const list = await navigator.hid.getDevices();
    const ds = list.find((d) => d.vendorId === 0x054c && (d.productId === 0x0ce6 || d.productId === 0x0df2));
    if (!ds) return false;
    return this.attach(ds);
  }

  async requestConnect() {
    if (!DualSenseWebDriver.supportsWebHID()) {
      throw new Error('Current browser does not support WebHID (use desktop Chrome / Edge over HTTPS or localhost)');
    }
    const devices = await navigator.hid.requestDevice({
      filters: [
        { vendorId: 0x054c, productId: 0x0ce6 },
        { vendorId: 0x054c, productId: 0x0df2 },
      ],
    });
    if (!devices || devices.length === 0) return false;
    return this.attach(devices[0]);
  }

  async attach(device) {
    this.detach();
    if (!device.opened) {
      await device.open();
    }
    this.device = device;
    // Detect BT vs USB from output report length or input report sizes
    this.isBluetooth = device.collections.some((c) =>
      (c.inputReports || []).some((r) => r.reportId === 0x31)
    );
    this.hidActive = true;
    device.addEventListener('inputreport', this._onInputReport);
    this.onStatusChange({
      mode: this.isBluetooth ? 'webhid-bt' : 'webhid-usb',
      name: device.productName || 'DualSense Wireless Controller',
    });
    this._flushOutputReport();
    return true;
  }

  detach() {
    if (this.device) {
      this.device.removeEventListener('inputreport', this._onInputReport);
      this.device = null;
    }
    this.hidActive = false;
    this.onStatusChange({ mode: 'gamepad', name: 'Standard Gamepad / Keyboard' });
  }

  _onInputReport(event) {
    const { reportId, data } = event;
    if (reportId !== 0x01 && reportId !== 0x31) return;
    // Bluetooth report 0x31 carries 1 extra byte prefix before sticks
    const off = reportId === 0x31 ? 1 : 0;
    if (data.byteLength < off + 40) return;

    const s = this.state;
    s.lx = u8ToAxis16(data.getUint8(off + 0));
    s.ly = u8ToAxis16(data.getUint8(off + 1));
    s.rx = u8ToAxis16(data.getUint8(off + 2));
    s.ry = u8ToAxis16(data.getUint8(off + 3));
    s.l2 = data.getUint8(off + 4);
    s.r2 = data.getUint8(off + 5);

    const b0 = data.getUint8(off + 7);
    const b1 = data.getUint8(off + 8);
    const b2 = data.getUint8(off + 9);

    let mask = 0;
    const hat = b0 & 0x0f;
    if (hat < 8) mask |= DPAD_HAT_TO_MASK[hat];
    if (b0 & 0x10) mask |= CHIAKI_BTN.SQUARE;
    if (b0 & 0x20) mask |= CHIAKI_BTN.CROSS;
    if (b0 & 0x40) mask |= CHIAKI_BTN.CIRCLE;
    if (b0 & 0x80) mask |= CHIAKI_BTN.TRIANGLE;

    if (b1 & 0x01) mask |= CHIAKI_BTN.L1;
    if (b1 & 0x02) mask |= CHIAKI_BTN.R1;
    if (b1 & 0x10) mask |= CHIAKI_BTN.SHARE;
    if (b1 & 0x20) mask |= CHIAKI_BTN.OPTIONS;
    if (b1 & 0x40) mask |= CHIAKI_BTN.L3;
    if (b1 & 0x80) mask |= CHIAKI_BTN.R3;

    if (b2 & 0x01) mask |= CHIAKI_BTN.PS;
    if (b2 & 0x02) mask |= CHIAKI_BTN.TOUCHPAD;
    s.buttons = mask | this._keyState;

    // 6-axis IMU (DualSense 16-bit signed LE -> rad/s & g)
    if (data.byteLength >= off + 27) {
      const GYRO_TO_RAD = (2000.0 * Math.PI / 180.0) / 32768.0;
      const ACCEL_TO_G = 1.0 / 8192.0;
      s.gx = s16LE(data, off + 15) * GYRO_TO_RAD;
      s.gy = s16LE(data, off + 17) * GYRO_TO_RAD;
      s.gz = s16LE(data, off + 19) * GYRO_TO_RAD;
      s.ax = s16LE(data, off + 21) * ACCEL_TO_G;
      s.ay = s16LE(data, off + 23) * ACCEL_TO_G;
      s.az = s16LE(data, off + 25) * ACCEL_TO_G;
    }

    // 2-finger Touchpad (1920x1080 surface)
    const t0Raw = data.getUint8(off + 32);
    if (!(t0Raw & 0x80)) {
      s.t0Id = t0Raw & 0x7f;
      const b33 = data.getUint8(off + 33);
      const b34 = data.getUint8(off + 34);
      const b35 = data.getUint8(off + 35);
      s.t0X = ((b34 & 0x0f) << 8) | b33;
      s.t0Y = (b35 << 4) | ((b34 & 0xf0) >> 4);
    } else {
      s.t0Id = -1;
    }

    const t1Raw = data.getUint8(off + 36);
    if (!(t1Raw & 0x80)) {
      s.t1Id = t1Raw & 0x7f;
      const b37 = data.getUint8(off + 37);
      const b38 = data.getUint8(off + 38);
      const b39 = data.getUint8(off + 39);
      s.t1X = ((b38 & 0x0f) << 8) | b37;
      s.t1Y = (b39 << 4) | ((b38 & 0xf0) >> 4);
    } else {
      s.t1Id = -1;
    }

    // Battery status byte (USB payload[52], BT payload[53])
    if (data.byteLength >= off + 53) {
      const batt = data.getUint8(off + 52);
      const lvl = Math.min(8, batt & 0x0f);
      this.batteryPct = Math.min(100, Math.round(((lvl + 0.5) / 9) * 100));
      this.batteryCharging = !!(batt & 0x10);
    }
    if (this.onTelemetry) {
      this.onTelemetry(s, this.batteryPct, this.batteryCharging);
    }
  }

  setKeyboardMask(mask) {
    this._keyState = mask >>> 0;
  }

  sampleStandardGamepad() {
    const s = this.state;
    if (this.hidActive) {
      s.buttons |= this._keyState;
      return;
    }
    let mask = this._keyState;
    let l2 = 0;
    let r2 = 0;
    let lx = 0;
    let ly = 0;
    let rx = 0;
    let ry = 0;

    const pads = navigator.getGamepads ? navigator.getGamepads() : [];
    const gp = Array.from(pads).find((p) => p && p.connected);
    if (gp) {
      const btn = (idx) => !!(gp.buttons[idx] && gp.buttons[idx].pressed);
      if (btn(0)) mask |= CHIAKI_BTN.CROSS;
      if (btn(1)) mask |= CHIAKI_BTN.CIRCLE;
      if (btn(2)) mask |= CHIAKI_BTN.SQUARE;
      if (btn(3)) mask |= CHIAKI_BTN.TRIANGLE;
      if (btn(4)) mask |= CHIAKI_BTN.L1;
      if (btn(5)) mask |= CHIAKI_BTN.R1;
      l2 = Math.round((gp.buttons[6]?.value || 0) * 255);
      r2 = Math.round((gp.buttons[7]?.value || 0) * 255);
      if (btn(8)) mask |= CHIAKI_BTN.SHARE;
      if (btn(9)) mask |= CHIAKI_BTN.OPTIONS;
      if (btn(10)) mask |= CHIAKI_BTN.L3;
      if (btn(11)) mask |= CHIAKI_BTN.R3;
      if (btn(12)) mask |= CHIAKI_BTN.DPAD_UP;
      if (btn(13)) mask |= CHIAKI_BTN.DPAD_DOWN;
      if (btn(14)) mask |= CHIAKI_BTN.DPAD_LEFT;
      if (btn(15)) mask |= CHIAKI_BTN.DPAD_RIGHT;
      if (btn(16)) mask |= CHIAKI_BTN.PS;
      if (btn(17)) mask |= CHIAKI_BTN.TOUCHPAD;
      lx = fToAxis16(gp.axes[0] || 0);
      ly = fToAxis16(gp.axes[1] || 0);
      rx = fToAxis16(gp.axes[2] || 0);
      ry = fToAxis16(gp.axes[3] || 0);
    }

    s.buttons = mask;
    s.l2 = l2;
    s.r2 = r2;
    s.lx = lx;
    s.ly = ly;
    s.rx = rx;
    s.ry = ry;
    s.t0Id = -1;
    s.t1Id = -1;
  }

  encodeBinaryPacket() {
    this.sampleStandardGamepad();
    const s = this.state;
    const dv = this._packetView;
    dv.setUint8(0, 1);
    dv.setUint8(1, s.l2 & 0xff);
    dv.setUint8(2, s.r2 & 0xff);
    dv.setUint8(3, 0);
    dv.setUint32(4, s.buttons >>> 0, true);
    dv.setInt16(8, s.lx, true);
    dv.setInt16(10, s.ly, true);
    dv.setInt16(12, s.rx, true);
    dv.setInt16(14, s.ry, true);
    dv.setInt8(16, s.t0Id);
    dv.setInt8(17, s.t1Id);
    dv.setUint16(18, s.t0X, true);
    dv.setUint16(20, s.t0Y, true);
    dv.setUint16(22, s.t1X, true);
    dv.setUint16(24, s.t1Y, true);
    dv.setUint16(26, 0, true);
    dv.setFloat32(28, s.gx, true);
    dv.setFloat32(32, s.gy, true);
    dv.setFloat32(36, s.gz, true);
    dv.setFloat32(40, s.ax, true);
    dv.setFloat32(44, s.ay, true);
    dv.setFloat32(48, s.az, true);
    return this._packetBuf;
  }

  applyFeedbackBinary(buf) {
    const dv = new DataView(buf);
    if (buf.byteLength < 2) return;
    const kind = dv.getUint8(0);
    if (kind === 0xf1 && buf.byteLength >= 5) {
      const l16 = dv.getUint16(1, false);
      const r16 = dv.getUint16(3, false);
      this.rumbleLeft = Math.min(255, Math.round(((l16 >> 8) * this.rumbleScale)));
      this.rumbleRight = Math.min(255, Math.round(((r16 >> 8) * this.rumbleScale)));
      this._queueOutput();
    } else if (kind === 0xf2 && buf.byteLength >= 23) {
      this.trigLeftType = dv.getUint8(1);
      this.trigLeftData.set(new Uint8Array(buf, 2, 10));
      this.trigRightType = dv.getUint8(12);
      this.trigRightData.set(new Uint8Array(buf, 13, 10));
      this._queueOutput();
    } else if (kind === 0xf3 && buf.byteLength >= 4) {
      this.ledR = dv.getUint8(1);
      this.ledG = dv.getUint8(2);
      this.ledB = dv.getUint8(3);
      this._queueOutput();
    } else if (kind === 0xf4 && buf.byteLength >= 2) {
      this.playerIndex = dv.getUint8(1);
      this._queueOutput();
    }
  }

  testAdaptiveTriggerEffect(mode) {
    // Quick local tester so user can feel WebHID trigger resistance right away
    if (mode === 'weapon') {
      this.trigRightType = 0x25; // Feedback/weapon resistance
      this.trigRightData.set([0x90, 0x0a, 0xff, 0, 0, 0, 0, 0, 0, 0]);
      this.trigLeftType = 0x21;
      this.trigLeftData.set([0xff, 0x06, 0x3f, 0, 0, 0, 0, 0, 0, 0]);
    } else if (mode === 'pulse') {
      this.trigRightType = 0x26; // Vibration/automatic fire
      this.trigRightData.set([0x0f, 0x3f, 0x18, 0, 0, 0, 0, 0, 0, 0]);
      this.trigLeftType = 0x26;
      this.trigLeftData.set([0x0f, 0x3f, 0x18, 0, 0, 0, 0, 0, 0, 0]);
    } else {
      this.trigLeftType = 0x05;
      this.trigRightType = 0x05;
      this.trigLeftData.fill(0);
      this.trigRightData.fill(0);
    }
    this._flushOutputReport();
  }

  _queueOutput() {
    if (!this.hidActive || this._outputQueued) return;
    this._outputQueued = true;
    queueMicrotask(() => {
      this._outputQueued = false;
      this._flushOutputReport();
    });
  }

  async _flushOutputReport() {
    if (!this.device || !this.device.opened) return;
    const common = new Uint8Array(46);
    common[0] = 0xff; // valid_flag0: motors + triggers
    common[1] = 0xf7; // valid_flag1: leds + power
    common[2] = this.rumbleRight & 0xff;
    common[3] = this.rumbleLeft & 0xff;
    common[10] = this.triggersEnabled ? (this.trigRightType & 0xff) : 0x05;
    if (this.triggersEnabled) common.set(this.trigRightData, 11);
    common[21] = this.triggersEnabled ? (this.trigLeftType & 0xff) : 0x05;
    if (this.triggersEnabled) common.set(this.trigLeftData, 22);
    common[41] = 0x02;
    const ledMasks = [0x00, 0x04, 0x0a, 0x15, 0x1b];
    common[43] = ledMasks[Math.min(4, Math.max(0, this.playerIndex))];
    common[44] = this.ledR & 0xff;
    common[45] = this.ledG & 0xff;

    try {
      if (this.isBluetooth) {
        const bt = new Uint8Array(77);
        bt[0] = ((this._btSeq++ & 0x0f) << 4) | 0x02;
        bt[1] = 0x10; // DS_OUTPUT_TAG
        bt.set(common, 2);
        bt[48] = this.ledB & 0xff;
        const crc = crc32DualSenseBT([0xa2, 0x31], bt, 73);
        const dv = new DataView(bt.buffer);
        dv.setUint32(73, crc, true);
        await this.device.sendReport(0x31, bt);
      } else {
        const usb = new Uint8Array(47);
        usb.set(common, 0);
        usb[46] = this.ledB & 0xff;
        await this.device.sendReport(0x02, usb);
      }
    } catch (_) {
      // Ignore transient HID disconnect
    }
  }
}
