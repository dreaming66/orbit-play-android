package main

import (
	"embed"
	"encoding/json"
	"flag"
	"io/fs"
	"log"
	"net/http"
	"os"
	"path/filepath"
	"strconv"
	"strings"

	"github.com/gorilla/websocket"
)

//go:embed web/*
var embeddedWeb embed.FS

var upgrader = websocket.Upgrader{
	CheckOrigin: func(r *http.Request) bool { return true },
}

func main() {
	listenAddr := flag.String("listen", envOr("ORBIT_GATEWAY_LISTEN", "0.0.0.0:8090"), "HTTP listen address")
	dataDir := flag.String("data", envOr("ORBIT_GATEWAY_DATA", defaultDataDir()), "State directory")
	publicIP := flag.String("public-ip", os.Getenv("ORBIT_GATEWAY_PUBLIC_IP"), "Public IP for WebRTC ICE host candidates behind NAT")
	stunURLs := flag.String("stun", envOr("ORBIT_GATEWAY_STUN", "stun:stun.l.google.com:19302"), "Comma-separated STUN URLs")
	importState := flag.String("import-state", os.Getenv("ORBIT_PLAY_STATE_FILE"), "Optional path to Orbit Play desktop state.json/settings.json")
	autoImport := flag.Bool("auto-import", true, "Auto-import local Orbit Play pairings on startup if present")
	tlsCert := flag.String("tls-cert", os.Getenv("ORBIT_GATEWAY_TLS_CERT"), "Optional TLS certificate PEM (for HTTPS / remote WebHID)")
	tlsKey := flag.String("tls-key", os.Getenv("ORBIT_GATEWAY_TLS_KEY"), "Optional TLS private key PEM")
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

	var stuns []string
	for _, s := range strings.Split(*stunURLs, ",") {
		if trimmed := strings.TrimSpace(s); trimmed != "" {
			stuns = append(stuns, trimmed)
		}
	}
	gwCfg := GatewayConfig{STUNServers: stuns, PublicIP: strings.TrimSpace(*publicIP)}

	mux := http.NewServeMux()
	webRoot, err := fs.Sub(embeddedWeb, "web")
	if err != nil {
		log.Fatal(err)
	}
	mux.Handle("/", http.FileServer(http.FS(webRoot)))

	mux.HandleFunc("/api/hosts", func(w http.ResponseWriter, r *http.Request) {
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
	})

	mux.HandleFunc("/api/import-state", func(w http.ResponseWriter, r *http.Request) {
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
	})

	mux.HandleFunc("/api/pair", func(w http.ResponseWriter, r *http.Request) {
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
	})

	mux.HandleFunc("/api/wakeup", func(w http.ResponseWriter, r *http.Request) {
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
	})

	mux.HandleFunc("/api/link/status", func(w http.ResponseWriter, r *http.Request) {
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
	})

	mux.HandleFunc("/api/link/join", func(w http.ResponseWriter, r *http.Request) {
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
	})

	mux.HandleFunc("/ws", func(w http.ResponseWriter, r *http.Request) {
		ws, err := upgrader.Upgrade(w, r, nil)
		if err != nil {
			return
		}
		sess := NewGatewaySession(ws, store, linkMgr, gwCfg)
		sess.HandleLoop()
	})

	log.Printf("Orbit Web Gateway listening on %s (data=%s)", *listenAddr, *dataDir)
	if *tlsCert != "" && *tlsKey != "" {
		log.Fatal(http.ListenAndServeTLS(*listenAddr, *tlsCert, *tlsKey, mux))
	} else {
		log.Fatal(http.ListenAndServe(*listenAddr, mux))
	}
}

func envOr(k, fallback string) string {
	if v := strings.TrimSpace(os.Getenv(k)); v != "" {
		return v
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
