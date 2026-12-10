package main

import (
	"crypto/tls"
	"embed"
	"encoding/json"
	"flag"
	"fmt"
	"io/fs"
	"log"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"

	"github.com/gorilla/websocket"
	"github.com/pion/ice/v4"
	"github.com/pion/webrtc/v4"
)

//go:embed web/*
var embeddedWeb embed.FS

var upgrader = websocket.Upgrader{
	CheckOrigin: func(r *http.Request) bool { return true },
}

func main() {
	listenAddr := flag.String("listen", envOr("ORBIT_GATEWAY_LISTEN", "0.0.0.0:8090"), "HTTP/HTTPS listen address")
	dataDir := flag.String("data", envOr("ORBIT_GATEWAY_DATA", defaultDataDir()), "State directory")
	publicIP := flag.String("public-ip", os.Getenv("ORBIT_GATEWAY_PUBLIC_IP"), "Public IP for WebRTC ICE host candidates behind NAT")
	stunURLs := flag.String("stun", envOr("ORBIT_GATEWAY_STUN", "stun:stun.l.google.com:19302"), "Comma-separated STUN URLs")
	importState := flag.String("import-state", os.Getenv("ORBIT_PLAY_STATE_FILE"), "Optional path to Orbit Play console.json/state.json")
	autoImport := flag.Bool("auto-import", true, "Auto-import local Orbit Play pairings on startup if present")
	password := flag.String("password", os.Getenv("ORBIT_GATEWAY_PASSWORD"), "Access password protecting the web service (optional locally)")
	autoTLS := flag.Bool("auto-tls", envBool("ORBIT_GATEWAY_AUTO_TLS", false), "Generate a self-signed TLS certificate in data/tls when no -tls-cert is provided")
	tlsCert := flag.String("tls-cert", os.Getenv("ORBIT_GATEWAY_TLS_CERT"), "Optional TLS certificate PEM (for HTTPS / remote WebHID)")
	tlsKey := flag.String("tls-key", os.Getenv("ORBIT_GATEWAY_TLS_KEY"), "Optional TLS private key PEM")
	webrtcPort := flag.Int("webrtc-port", envInt("ORBIT_GATEWAY_WEBRTC_PORT", 0), "Optional single fixed UDP/TCP port for WebRTC ICE Mux (0 = ephemeral)")
	flag.Parse()

	bridgeInitOnce()
	store := NewHostStore(*dataDir)
	linkMgr := NewLinkManager(*dataDir)
	defer linkMgr.Stop()
	if *importState != "" || *autoImport {
		if n, err := store.ImportOrbitPlayState(*importState); err == nil && n > 0 {
			log.Printf("Imported %d console pairing(s) from Orbit Play local state", n)
		}
	}

	auth := NewAuthManager(*dataDir, *password)
	if auth.Enabled() {
		log.Printf("Access password protection ENABLED")
	}

	var stuns []string
	for _, s := range strings.Split(*stunURLs, ",") {
		if trimmed := strings.TrimSpace(s); trimmed != "" {
			stuns = append(stuns, trimmed)
		}
	}

	var udpMux ice.UDPMux
	var tcpMux ice.TCPMux
	if *webrtcPort > 0 {
		udpAddr := &net.UDPAddr{IP: net.IPv4zero, Port: *webrtcPort}
		udpConn, err := net.ListenUDP("udp4", udpAddr)
		if err != nil {
			log.Fatalf("Failed to bind WebRTC UDP port %d: %v", *webrtcPort, err)
		}
		defer udpConn.Close()
		udpMux = webrtc.NewICEUDPMux(nil, udpConn)

		if tcpLn, err := net.Listen("tcp4", fmt.Sprintf("0.0.0.0:%d", *webrtcPort)); err == nil {
			defer tcpLn.Close()
			tcpMux = webrtc.NewICETCPMux(nil, tcpLn, 8)
		}
		log.Printf("WebRTC ICE Mux listening on UDP/TCP port %d", *webrtcPort)
	}

	gwCfg := GatewayConfig{
		STUNServers: stuns,
		PublicIP:    strings.TrimSpace(*publicIP),
		UDPMux:      udpMux,
		TCPMux:      tcpMux,
	}

	mux := http.NewServeMux()
	webRoot, err := fs.Sub(embeddedWeb, "web")
	if err != nil {
		log.Fatal(err)
	}
	mux.Handle("/", http.FileServer(http.FS(webRoot)))

	mux.HandleFunc("/api/auth/status", func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, http.StatusOK, map[string]any{
			"auth_required": auth.Enabled(),
			"authenticated": auth.IsAuthenticated(r),
		})
	})

	mux.HandleFunc("/api/login", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			w.WriteHeader(http.StatusMethodNotAllowed)
			return
		}
		var req struct {
			Password string `json:"password"`
			Remember *bool  `json:"remember"`
		}
		if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
			writeJSON(w, http.StatusBadRequest, map[string]any{"error": "invalid json"})
			return
		}
		ok, retrySec := auth.VerifyPassword(ClientIP(r), req.Password)
		if !ok {
			if retrySec > 0 {
				writeJSON(w, http.StatusTooManyRequests, map[string]any{"error": fmt.Sprintf("尝试次数过多，请 %d 秒后重试", retrySec)})
				return
			}
			writeJSON(w, http.StatusUnauthorized, map[string]any{"error": "访问密码不正确"})
			return
		}
		ttl := 24 * time.Hour
		if req.Remember == nil || *req.Remember {
			ttl = 7 * 24 * time.Hour
		}
		auth.SetCookie(w, r, ttl)
		writeJSON(w, http.StatusOK, map[string]any{"authenticated": true})
	})

	mux.HandleFunc("/api/logout", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			w.WriteHeader(http.StatusMethodNotAllowed)
			return
		}
		auth.ClearCookie(w, r)
		writeJSON(w, http.StatusOK, map[string]any{"authenticated": false})
	})

	mux.HandleFunc("/api/hosts", auth.RequireAuth(func(w http.ResponseWriter, r *http.Request) {
		switch r.Method {
		case http.MethodGet:
			writeJSON(w, http.StatusOK, map[string]any{"hosts": store.ListPublic()})
		case http.MethodDelete:
			id := r.URL.Query().Get("id")
			if id == "" {
				writeJSON(w, http.StatusBadRequest, map[string]any{"error": "missing id"})
				return
			}
			if err := store.Delete(id); err != nil {
				writeJSON(w, http.StatusInternalServerError, map[string]any{"error": err.Error()})
				return
			}
			writeJSON(w, http.StatusOK, map[string]any{"hosts": store.ListPublic()})
		default:
			w.WriteHeader(http.StatusMethodNotAllowed)
		}
	}))

	mux.HandleFunc("/api/import-state", auth.RequireAuth(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			w.WriteHeader(http.StatusMethodNotAllowed)
			return
		}
		var req struct {
			Path string `json:"path"`
		}
		_ = json.NewDecoder(r.Body).Decode(&req)
		n, err := store.ImportOrbitPlayState(req.Path)
		if err != nil {
			writeJSON(w, http.StatusBadRequest, map[string]any{"error": err.Error()})
			return
		}
		writeJSON(w, http.StatusOK, map[string]any{"imported": n, "hosts": store.ListPublic()})
	}))

	mux.HandleFunc("/api/pair", auth.RequireAuth(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			w.WriteHeader(http.StatusMethodNotAllowed)
			return
		}
		var req struct {
			Host      string `json:"host"`
			Name      string `json:"name"`
			AccountID string `json:"account_id"`
			Pin       string `json:"pin"`
			PS5       *bool  `json:"ps5"`
		}
		if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
			writeJSON(w, http.StatusBadRequest, map[string]any{"error": "invalid json"})
			return
		}
		pinVal, err := strconv.ParseUint(strings.TrimSpace(req.Pin), 10, 32)
		if err != nil {
			writeJSON(w, http.StatusBadRequest, map[string]any{"error": "pin must be 8 digits"})
			return
		}
		ps5 := true
		if req.PS5 != nil {
			ps5 = *req.PS5
		}
		regKey, morning, nick, err := bridgePair(strings.TrimSpace(req.Host), strings.TrimSpace(req.AccountID), uint32(pinVal), ps5)
		if err != nil {
			writeJSON(w, http.StatusBadRequest, map[string]any{"error": err.Error()})
			return
		}
		name := strings.TrimSpace(req.Name)
		if name == "" {
			name = nick
		}
		if name == "" {
			name = "PS5"
		}
		if err := store.Upsert(SavedConsole{
			ID:        strings.TrimSpace(req.Host),
			Name:      name,
			Host:      strings.TrimSpace(req.Host),
			Target:    "PS5_1",
			PS5:       ps5,
			RegistKey: regKey,
			Morning:   morning,
		}); err != nil {
			writeJSON(w, http.StatusInternalServerError, map[string]any{"error": err.Error()})
			return
		}
		writeJSON(w, http.StatusOK, map[string]any{"hosts": store.ListPublic()})
	}))

	mux.HandleFunc("/api/wakeup", auth.RequireAuth(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			w.WriteHeader(http.StatusMethodNotAllowed)
			return
		}
		var req struct {
			HostID string `json:"host_id"`
		}
		if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
			writeJSON(w, http.StatusBadRequest, map[string]any{"error": "invalid json"})
			return
		}
		c, ok := store.Get(req.HostID)
		if !ok {
			writeJSON(w, http.StatusNotFound, map[string]any{"error": "console not found"})
			return
		}
		if err := bridgeWakeup(c.Host, c.RegistKey, c.PS5); err != nil {
			writeJSON(w, http.StatusBadRequest, map[string]any{"error": err.Error()})
			return
		}
		writeJSON(w, http.StatusOK, map[string]any{"ok": true})
	}))

	mux.HandleFunc("/api/link/status", auth.RequireAuth(func(w http.ResponseWriter, r *http.Request) {
		if !linkMgr.Available() {
			writeJSON(w, http.StatusOK, map[string]any{"available": false})
			return
		}
		st, err := linkMgr.Status()
		if err != nil {
			writeJSON(w, http.StatusBadRequest, map[string]any{"available": true, "error": err.Error()})
			return
		}
		writeJSON(w, http.StatusOK, map[string]any{"available": true, "status": st})
	}))

	mux.HandleFunc("/api/link/join", auth.RequireAuth(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			w.WriteHeader(http.StatusMethodNotAllowed)
			return
		}
		var req struct {
			Server string `json:"server"`
			Code   string `json:"code"`
		}
		if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
			writeJSON(w, http.StatusBadRequest, map[string]any{"error": "invalid json"})
			return
		}
		st, err := linkMgr.Join(strings.TrimSpace(req.Server), strings.TrimSpace(req.Code))
		if err != nil {
			writeJSON(w, http.StatusBadRequest, map[string]any{"error": err.Error()})
			return
		}
		writeJSON(w, http.StatusOK, map[string]any{"ok": true, "status": st})
	}))

	mux.HandleFunc("/ws", auth.RequireAuth(func(w http.ResponseWriter, r *http.Request) {
		ws, err := upgrader.Upgrade(w, r, nil)
		if err != nil {
			return
		}
		sess := NewGatewaySession(ws, store, linkMgr, gwCfg)
		sess.HandleLoop()
	}))

	certFile, keyFile := strings.TrimSpace(*tlsCert), strings.TrimSpace(*tlsKey)
	if certFile == "" && keyFile == "" && *autoTLS {
		var err error
		certFile, keyFile, err = EnsureAutoTLS(*dataDir, strings.TrimSpace(*publicIP))
		if err != nil {
			log.Fatalf("Failed to generate auto-TLS certificate: %v", err)
		}
		log.Printf("Auto-TLS certificate ready: %s", certFile)
	}

	srv := &http.Server{
		Addr:              *listenAddr,
		Handler:           mux,
		ReadHeaderTimeout: 10 * time.Second,
	}

	if certFile != "" && keyFile != "" {
		srv.TLSConfig = &tls.Config{MinVersion: tls.VersionTLS12}
		log.Printf("Orbit Web Gateway listening on https://%s (data=%s)", *listenAddr, *dataDir)
		log.Fatal(srv.ListenAndServeTLS(certFile, keyFile))
	} else {
		log.Printf("Orbit Web Gateway listening on http://%s (data=%s)", *listenAddr, *dataDir)
		log.Fatal(srv.ListenAndServe())
	}
}

func envOr(k, fallback string) string {
	if v := strings.TrimSpace(os.Getenv(k)); v != "" {
		return v
	}
	return fallback
}

func envBool(k string, fallback bool) bool {
	v := strings.TrimSpace(strings.ToLower(os.Getenv(k)))
	if v == "1" || v == "true" || v == "yes" || v == "on" {
		return true
	}
	if v == "0" || v == "false" || v == "no" || v == "off" {
		return false
	}
	return fallback
}

func envInt(k string, fallback int) int {
	v := strings.TrimSpace(os.Getenv(k))
	if v == "" {
		return fallback
	}
	if n, err := strconv.Atoi(v); err == nil {
		return n
	}
	return fallback
}

func defaultDataDir() string {
	home, err := os.UserHomeDir()
	if err != nil {
		return "./data"
	}
	return filepath.Join(home, ".orbit-web-gateway")
}

func writeJSON(w http.ResponseWriter, code int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(code)
	_ = json.NewEncoder(w).Encode(v)
}
