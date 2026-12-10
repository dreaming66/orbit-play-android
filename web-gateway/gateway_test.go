package main

import (
	"bytes"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/gorilla/websocket"
	"github.com/pion/webrtc/v4"
)

func TestHostStoreImportAndCRUD(t *testing.T) {
	dir := t.TempDir()
	store := NewHostStore(dir)
	if len(store.ListPublic()) != 0 {
		t.Fatalf("expected empty store")
	}

	sampleState := `{
		"host": "192.168.1.50",
		"console_name": "LivingRoom-PS5",
		"registration": {
			"host": "192.168.1.50",
			"target": "PS5_1",
			"regist_key": "01020304",
			"morning": "00112233445566778899aabbccddeeff",
			"nickname": "LivingRoom-PS5",
			"ps5": true
		},
		"registrations": {
			"192.168.1.50:stale": {
				"host": "192.168.1.50",
				"target": "PS5_1",
				"regist_key": "deadbeef",
				"morning": "ffffffffffffffffffffffffffffffff",
				"nickname": "LivingRoom-PS5",
				"ps5": true
			},
			"192.168.1.50:active": {
				"host": "192.168.1.50",
				"target": "PS5_1",
				"regist_key": "01020304",
				"morning": "00112233445566778899aabbccddeeff",
				"nickname": "LivingRoom-PS5",
				"ps5": true
			}
		}
	}`
	stateFile := filepath.Join(dir, "console.json")
	if err := os.WriteFile(stateFile, []byte(sampleState), 0o600); err != nil {
		t.Fatal(err)
	}
	n, err := store.ImportOrbitPlayState(stateFile)
	if err != nil {
		t.Fatalf("ImportOrbitPlayState failed: %v", err)
	}
	if n < 1 {
		t.Fatalf("expected at least 1 imported console, got %d", n)
	}
	got, ok := store.Get("192.168.1.50")
	if !ok || got.RegistKey != "01020304" {
		t.Fatalf("expected active regist_key to win over stale entry, got %+v", got)
	}
	if regRaw, err := decodeRegistKey("01020304"); err != nil || string(regRaw) != "01020304" {
		t.Fatalf("decodeRegistKey mismatch: %q %v", regRaw, err)
	}
	if mRaw, err := decodeMorning("00112233445566778899aabbccddeeff"); err != nil || len(mRaw) != 16 {
		t.Fatalf("decodeMorning hex mismatch: %d %v", len(mRaw), err)
	}
	list := store.ListPublic()
	if len(list) != 1 || list[0].Host != "192.168.1.50" || list[0].Name != "LivingRoom-PS5" {
		t.Fatalf("unexpected imported list: %+v", list)
	}

	// Ensure persistence across reload
	reloaded := NewHostStore(dir)
	if len(reloaded.ListPublic()) != 1 {
		t.Fatalf("expected persistence across reload")
	}
	if err := reloaded.Delete("192.168.1.50"); err != nil {
		t.Fatal(err)
	}
	if len(reloaded.ListPublic()) != 0 {
		t.Fatalf("expected deletion to persist")
	}
}

func TestBinaryControllerPacketSafe(t *testing.T) {
	// Ensure short or bad-version packets safely no-op without panic
	bridgeSetControllerBinary(nil, nil)
	bridgeSetControllerBinary(nil, make([]byte, 10))
	pkt := make([]byte, 52)
	pkt[0] = 1
	bridgeSetControllerBinary(nil, pkt)
}

func TestWebRTCPeerConnectionOfferAnswer(t *testing.T) {
	dir := t.TempDir()
	store := NewHostStore(dir)
	sess := NewGatewaySession(nil, store, nil, GatewayConfig{})
	defer sess.Close()

	if err := sess.setupPeerConnection(nil); err != nil {
		t.Fatalf("setupPeerConnection failed: %v", err)
	}

	browserPC, err := webrtc.NewPeerConnection(webrtc.Configuration{})
	if err != nil {
		t.Fatal(err)
	}
	defer browserPC.Close()

	if _, err := browserPC.AddTransceiverFromKind(webrtc.RTPCodecTypeVideo, webrtc.RTPTransceiverInit{Direction: webrtc.RTPTransceiverDirectionRecvonly}); err != nil {
		t.Fatal(err)
	}
	if _, err := browserPC.AddTransceiverFromKind(webrtc.RTPCodecTypeAudio, webrtc.RTPTransceiverInit{Direction: webrtc.RTPTransceiverDirectionRecvonly}); err != nil {
		t.Fatal(err)
	}
	if _, err := browserPC.CreateDataChannel("input", nil); err != nil {
		t.Fatal(err)
	}

	offer, err := browserPC.CreateOffer(nil)
	if err != nil {
		t.Fatal(err)
	}
	if err := browserPC.SetLocalDescription(offer); err != nil {
		t.Fatal(err)
	}
	if err := sess.pc.SetRemoteDescription(offer); err != nil {
		t.Fatal(err)
	}
	answer, err := sess.pc.CreateAnswer(nil)
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(answer.SDP, "H264") || !strings.Contains(answer.SDP, "opus") {
		t.Fatalf("expected H264 and opus in SDP answer:\n%s", answer.SDP)
	}

	// Verify /api/hosts handler response shape
	req := httptest.NewRequest(http.MethodGet, "/api/hosts", nil)
	rec := httptest.NewRecorder()
	http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, http.StatusOK, map[string]any{"hosts": store.ListPublic()})
	}).ServeHTTP(rec, req)
	if rec.Code != http.StatusOK || !bytes.Contains(rec.Body.Bytes(), []byte(`"hosts"`)) {
		t.Fatalf("unexpected /api/hosts response: %d %s", rec.Code, rec.Body.String())
	}
	var parsed map[string]any
	if err := json.Unmarshal(rec.Body.Bytes(), &parsed); err != nil {
		t.Fatal(err)
	}
	_ = websocket.CloseNormalClosure
}

func TestAuthAndAutoTLS(t *testing.T) {
	dir := t.TempDir()
	auth := NewAuthManager(dir, "s3cr3t-pass!")
	if !auth.Enabled() {
		t.Fatalf("expected auth enabled")
	}

	// Protected endpoint must reject unauthenticated request
	req := httptest.NewRequest(http.MethodGet, "/api/hosts", nil)
	rec := httptest.NewRecorder()
	auth.RequireAuth(func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, http.StatusOK, map[string]any{"ok": true})
	})(rec, req)
	if rec.Code != http.StatusUnauthorized {
		t.Fatalf("expected 401 unauthorized, got %d", rec.Code)
	}

	// Wrong password rejected; correct password issues valid session token
	if ok, _ := auth.VerifyPassword("1.2.3.4", "wrong"); ok {
		t.Fatalf("wrong password should fail")
	}
	if ok, _ := auth.VerifyPassword("1.2.3.4", "s3cr3t-pass!"); !ok {
		t.Fatalf("correct password should succeed")
	}
	tok := auth.IssueSessionToken(24 * 60 * 60 * 1e9)
	if !auth.VerifyToken(tok) || auth.VerifyToken(tok+"tamper") {
		t.Fatalf("HMAC token verification mismatch")
	}

	// Auto-TLS generation
	certPath, keyPath, err := EnsureAutoTLS(dir, "192.0.2.10")
	if err != nil {
		t.Fatalf("EnsureAutoTLS failed: %v", err)
	}
	if _, err := os.Stat(certPath); err != nil {
		t.Fatalf("missing cert: %v", err)
	}
	if _, err := os.Stat(keyPath); err != nil {
		t.Fatalf("missing key: %v", err)
	}
}
