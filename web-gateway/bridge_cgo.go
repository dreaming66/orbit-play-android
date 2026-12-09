package main

/*
#cgo CFLAGS: -I${SRCDIR}/chiaki-bridge -I${SRCDIR}/.build/out/include -I${SRCDIR}/../third-party/chiaki-ng/lib/include
#cgo darwin LDFLAGS: ${SRCDIR}/.build/out/libchiaki.a ${SRCDIR}/.build/out/libcurl.a ${SRCDIR}/.build/out/libprotobuf-nanopb.a ${SRCDIR}/.build/out/libjerasure.a ${SRCDIR}/.build/out/libgf_complete.a -L/opt/homebrew/opt/openssl@3/lib -L/opt/homebrew/lib -ljson-c -lminiupnpc -levent -lcrypto -lssl -lz -lpthread -framework CoreServices -framework CoreFoundation -framework SystemConfiguration -framework Security
#cgo linux LDFLAGS: ${SRCDIR}/.build/out/libchiaki.a ${SRCDIR}/.build/out/libcurl.a ${SRCDIR}/.build/out/libprotobuf-nanopb.a ${SRCDIR}/.build/out/libjerasure.a ${SRCDIR}/.build/out/libgf_complete.a -ljson-c -lminiupnpc -levent -lcrypto -lssl -lz -lpthread -ldl -lm

#include "bridge.h"
#include <stdlib.h>
*/
import "C"
import (
	"encoding/base64"
	"encoding/binary"
	"encoding/hex"
	"errors"
	"math"
	"strings"
	"sync"
	"sync/atomic"
	"unsafe"
)

var (
	sessionCounter uint64
	sessionsMu     sync.RWMutex
	activeSessions = make(map[uint64]*GatewaySession)
)

func registerSession(s *GatewaySession) uint64 {
	id := atomic.AddUint64(&sessionCounter, 1)
	sessionsMu.Lock()
	activeSessions[id] = s
	sessionsMu.Unlock()
	return id
}

func unregisterSession(id uint64) {
	sessionsMu.Lock()
	delete(activeSessions, id)
	sessionsMu.Unlock()
}

func lookupSession(id uint64) *GatewaySession {
	sessionsMu.RLock()
	s := activeSessions[id]
	sessionsMu.RUnlock()
	return s
}

func bridgeInitOnce() {
	C.orbit_bridge_init_once()
}

func decodeRegistKey(val string) ([]byte, error) {
	trimmed := strings.TrimSpace(val)
	if trimmed == "" {
		return nil, errors.New("empty regist_key")
	}
	if len(trimmed) <= 16 {
		return []byte(trimmed), nil
	}
	raw, err := base64.StdEncoding.DecodeString(trimmed)
	if err != nil || len(raw) == 0 {
		return nil, errors.New("invalid regist_key")
	}
	return raw, nil
}

func decodeMorning(val string) ([]byte, error) {
	trimmed := strings.TrimSpace(val)
	if len(trimmed) == 32 {
		if raw, err := hex.DecodeString(trimmed); err == nil && len(raw) == 16 {
			return raw, nil
		}
	}
	raw, err := base64.StdEncoding.DecodeString(trimmed)
	if err != nil || len(raw) == 0 {
		return nil, errors.New("invalid morning key")
	}
	return raw, nil
}

func bridgeWakeup(host, registKey string, ps5 bool) error {
	raw, err := decodeRegistKey(registKey)
	if err != nil {
		return err
	}
	cHost := C.CString(host)
	defer C.free(unsafe.Pointer(cHost))
	ps5Flag := C.int(0)
	if ps5 {
		ps5Flag = 1
	}
	rc := C.orbit_bridge_wakeup(cHost, (*C.uint8_t)(unsafe.Pointer(&raw[0])), C.size_t(len(raw)), ps5Flag)
	if rc != 0 {
		return errors.New("failed to send wakeup packet")
	}
	return nil
}

func bridgePair(host, accountIDB64 string, pin uint32, ps5 bool) (registKey, morningHex, nickname string, err error) {
	accRaw, err := base64.StdEncoding.DecodeString(accountIDB64)
	if err != nil || len(accRaw) != 8 {
		return "", "", "", errors.New("psn_account_id must be 8-byte base64")
	}
	cHost := C.CString(host)
	defer C.free(unsafe.Pointer(cHost))
	ps5Flag := C.int(0)
	if ps5 {
		ps5Flag = 1
	}
	res := C.orbit_bridge_pair(
		cHost,
		(*C.uint8_t)(unsafe.Pointer(&accRaw[0])),
		C.size_t(len(accRaw)),
		C.uint32_t(pin),
		ps5Flag,
	)
	if res.ok == 0 {
		return "", "", "", errors.New(C.GoString(&res.error[0]))
	}
	return C.GoString(&res.regist_key[0]), C.GoString(&res.morning_hex[0]), C.GoString(&res.nickname[0]), nil
}

func bridgeStartSession(handle uint64, host, registKey, morning string, width, height, fps, bitrateKbps, codec int) (*C.orbit_bridge_session_t, error) {
	regRaw, err := decodeRegistKey(registKey)
	if err != nil {
		return nil, err
	}
	mornRaw, err := decodeMorning(morning)
	if err != nil {
		return nil, err
	}
	cHost := C.CString(host)
	defer C.free(unsafe.Pointer(cHost))

	sess := C.orbit_bridge_start(
		C.uint64_t(handle),
		cHost,
		(*C.uint8_t)(unsafe.Pointer(&regRaw[0])),
		C.size_t(len(regRaw)),
		(*C.uint8_t)(unsafe.Pointer(&mornRaw[0])),
		C.size_t(len(mornRaw)),
		C.int(width),
		C.int(height),
		C.int(fps),
		C.int(bitrateKbps),
		C.int(codec),
	)
	if sess == nil {
		return nil, errors.New("failed to start remote play session")
	}
	return sess, nil
}

// Binary controller packet format (little-endian, 48 bytes):
// [0]     uint8   version = 1
// [1]     uint8   l2
// [2]     uint8   r2
// [3]     uint8   reserved
// [4..7]  uint32  buttons
// [8..9]  int16   lx
// [10..11] int16  ly
// [12..13] int16  rx
// [14..15] int16  ry
// [16]    int8    t0_id (-1 if up)
// [17]    int8    t1_id (-1 if up)
// [18..19] uint16 t0_x
// [20..21] uint16 t0_y
// [22..23] uint16 t1_x
// [24..25] uint16 t1_y
// [26..27] uint16 reserved
// [28..39] float32 gx, gy, gz
// [40..51] float32 ax, ay, az
// Total = 52 bytes
func bridgeSetControllerBinary(sess *C.orbit_bridge_session_t, buf []byte) {
	if sess == nil || len(buf) < 52 || buf[0] != 1 {
		return
	}
	var pkt C.orbit_bridge_controller_packet_t
	pkt.l2 = C.uint8_t(buf[1])
	pkt.r2 = C.uint8_t(buf[2])
	pkt.buttons = C.uint32_t(binary.LittleEndian.Uint32(buf[4:8]))
	pkt.lx = C.int16_t(int16(binary.LittleEndian.Uint16(buf[8:10])))
	pkt.ly = C.int16_t(int16(binary.LittleEndian.Uint16(buf[10:12])))
	pkt.rx = C.int16_t(int16(binary.LittleEndian.Uint16(buf[12:14])))
	pkt.ry = C.int16_t(int16(binary.LittleEndian.Uint16(buf[14:16])))
	pkt.t0_id = C.int8_t(int8(buf[16]))
	pkt.t1_id = C.int8_t(int8(buf[17]))
	pkt.t0_x = C.uint16_t(binary.LittleEndian.Uint16(buf[18:20]))
	pkt.t0_y = C.uint16_t(binary.LittleEndian.Uint16(buf[20:22]))
	pkt.t1_x = C.uint16_t(binary.LittleEndian.Uint16(buf[22:24]))
	pkt.t1_y = C.uint16_t(binary.LittleEndian.Uint16(buf[24:26]))
	pkt.gx = C.float(math.Float32frombits(binary.LittleEndian.Uint32(buf[28:32])))
	pkt.gy = C.float(math.Float32frombits(binary.LittleEndian.Uint32(buf[32:36])))
	pkt.gz = C.float(math.Float32frombits(binary.LittleEndian.Uint32(buf[36:40])))
	pkt.ax = C.float(math.Float32frombits(binary.LittleEndian.Uint32(buf[40:44])))
	pkt.ay = C.float(math.Float32frombits(binary.LittleEndian.Uint32(buf[44:48])))
	pkt.az = C.float(math.Float32frombits(binary.LittleEndian.Uint32(buf[48:52])))
	C.orbit_bridge_set_controller(sess, &pkt)
}

func bridgeRequestIDR(sess *C.orbit_bridge_session_t) {
	if sess != nil {
		C.orbit_bridge_request_idr(sess)
	}
}

func bridgeSendPIN(sess *C.orbit_bridge_session_t, pin string) {
	if sess == nil {
		return
	}
	cPin := C.CString(pin)
	defer C.free(unsafe.Pointer(cPin))
	C.orbit_bridge_send_pin(sess, cPin)
}

func bridgeStopSession(sess *C.orbit_bridge_session_t) {
	if sess != nil {
		C.orbit_bridge_stop(sess)
	}
}

type BridgeSession struct {
	handle uint64
	ptr    *C.orbit_bridge_session_t
	mu     sync.Mutex
	closed bool
}

func StartBridgeSession(owner *GatewaySession, host, registKeyB64, morningB64 string, width, height, fps, bitrateKbps, codec int) (*BridgeSession, error) {
	handle := registerSession(owner)
	ptr, err := bridgeStartSession(handle, host, registKeyB64, morningB64, width, height, fps, bitrateKbps, codec)
	if err != nil {
		unregisterSession(handle)
		return nil, err
	}
	return &BridgeSession{handle: handle, ptr: ptr}, nil
}

func (b *BridgeSession) SetControllerBinary(buf []byte) {
	b.mu.Lock()
	defer b.mu.Unlock()
	if !b.closed && b.ptr != nil {
		bridgeSetControllerBinary(b.ptr, buf)
	}
}

func (b *BridgeSession) RequestIDR() {
	b.mu.Lock()
	defer b.mu.Unlock()
	if !b.closed && b.ptr != nil {
		bridgeRequestIDR(b.ptr)
	}
}

func (b *BridgeSession) SendPIN(pin string) {
	b.mu.Lock()
	defer b.mu.Unlock()
	if !b.closed && b.ptr != nil {
		bridgeSendPIN(b.ptr, pin)
	}
}

func (b *BridgeSession) Stop() {
	b.mu.Lock()
	if b.closed {
		b.mu.Unlock()
		return
	}
	b.closed = true
	ptr := b.ptr
	handle := b.handle
	b.ptr = nil
	b.mu.Unlock()

	unregisterSession(handle)
	if ptr != nil {
		bridgeStopSession(ptr)
	}
}

//export goOnVideoFrame
func goOnVideoFrame(handle C.uint64_t, data unsafe.Pointer, size C.int) {
	s := lookupSession(uint64(handle))
	if s == nil || size <= 0 {
		return
	}
	buf := C.GoBytes(data, size)
	s.onVideoFrame(buf)
}

//export goOnAudioHeader
func goOnAudioHeader(handle C.uint64_t, channels C.int, rate C.int, frameSize C.int) {
	s := lookupSession(uint64(handle))
	if s == nil {
		return
	}
	s.onAudioHeader(int(channels), int(rate), int(frameSize))
}

//export goOnAudioFrame
func goOnAudioFrame(handle C.uint64_t, data unsafe.Pointer, size C.int) {
	s := lookupSession(uint64(handle))
	if s == nil || size <= 0 {
		return
	}
	buf := C.GoBytes(data, size)
	s.onAudioFrame(buf)
}

//export goOnConnected
func goOnConnected(handle C.uint64_t) {
	if s := lookupSession(uint64(handle)); s != nil {
		s.sendControlJSON(map[string]any{"type": "connected"})
	}
}

//export goOnQuit
func goOnQuit(handle C.uint64_t, reason C.int, msg *C.char) {
	if s := lookupSession(uint64(handle)); s != nil {
		s.sendControlJSON(map[string]any{
			"type":   "quit",
			"reason": int(reason),
			"msg":    C.GoString(msg),
		})
	}
}

//export goOnPinRequest
func goOnPinRequest(handle C.uint64_t, incorrect C.int) {
	if s := lookupSession(uint64(handle)); s != nil {
		s.sendControlJSON(map[string]any{
			"type":      "pin_required",
			"incorrect": incorrect != 0,
		})
	}
}

//export goOnRumble
func goOnRumble(handle C.uint64_t, left16 C.int, right16 C.int) {
	s := lookupSession(uint64(handle))
	if s == nil {
		return
	}
	pkt := [5]byte{0xF1, byte(uint16(left16) >> 8), byte(uint16(left16)), byte(uint16(right16) >> 8), byte(uint16(right16))}
	s.sendControlBinary(pkt[:])
}

//export goOnTriggerEffects
func goOnTriggerEffects(handle C.uint64_t, typeLeft C.int, leftData unsafe.Pointer, typeRight C.int, rightData unsafe.Pointer) {
	s := lookupSession(uint64(handle))
	if s == nil {
		return
	}
	left := C.GoBytes(leftData, 10)
	right := C.GoBytes(rightData, 10)
	pkt := make([]byte, 23)
	pkt[0] = 0xF2
	pkt[1] = byte(typeLeft)
	copy(pkt[2:12], left)
	pkt[12] = byte(typeRight)
	copy(pkt[13:23], right)
	s.sendControlBinary(pkt)
}

//export goOnLedColor
func goOnLedColor(handle C.uint64_t, r C.int, g C.int, b C.int) {
	s := lookupSession(uint64(handle))
	if s == nil {
		return
	}
	pkt := [4]byte{0xF3, byte(r), byte(g), byte(b)}
	s.sendControlBinary(pkt[:])
}

//export goOnPlayerIndex
func goOnPlayerIndex(handle C.uint64_t, idx C.int) {
	s := lookupSession(uint64(handle))
	if s == nil {
		return
	}
	pkt := [2]byte{0xF4, byte(idx)}
	s.sendControlBinary(pkt[:])
}
