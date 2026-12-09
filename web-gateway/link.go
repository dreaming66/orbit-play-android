package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"sync"
	"time"
)

type LinkPeer struct {
	Key    string `json:"key"`
	Kind   string `json:"kind"`
	Name   string `json:"name"`
	Online bool   `json:"online"`
	Path   string `json:"path"`
}

type LinkForward struct {
	Peer     string `json:"peer"`
	Protocol string `json:"protocol"`
	Port     int    `json:"port"`
	Error    string `json:"error"`
}

type LinkStatus struct {
	Configured bool `json:"configured"`
	Server     struct {
		Address string `json:"address"`
		State   string `json:"state"`
	} `json:"server"`
	Peers    []LinkPeer    `json:"peers"`
	Forwards []LinkForward `json:"forwards"`
}

type LinkManager struct {
	mu      sync.Mutex
	binPath string
	dataDir string
	cmd     *exec.Cmd
	stdin   io.WriteCloser
	port    int
	started time.Time
}

func NewLinkManager(gatewayDataDir string) *LinkManager {
	return &LinkManager{
		binPath: findOrbitLinkNode(),
		dataDir: resolveLinkDataDir(gatewayDataDir),
	}
}

func findOrbitLinkNode() string {
	if env := os.Getenv("ORBIT_PLAY_LINK_NODE"); env != "" {
		if info, err := os.Stat(env); err == nil && !info.IsDir() {
			return env
		}
	}
	name := "orbit-link-node"
	if runtime.GOOS == "windows" {
		name += ".exe"
	}
	candidates := []string{
		filepath.Join("..", "native-link", "target", "release", name),
		filepath.Join(".", name),
		filepath.Join("/Applications", "Orbit Play.app", "Contents", "Frameworks", "link", name),
		filepath.Join("/usr", "local", "bin", name),
	}
	for _, c := range candidates {
		if info, err := os.Stat(c); err == nil && !info.IsDir() {
			if abs, err := filepath.Abs(c); err == nil {
				return abs
			}
			return c
		}
	}
	if p, err := exec.LookPath(name); err == nil {
		return p
	}
	return ""
}

func resolveLinkDataDir(gatewayDataDir string) string {
	local := filepath.Join(gatewayDataDir, "link")
	// Prefer dedicated gateway link folder if it is already configured.
	if entries, err := os.ReadDir(local); err == nil && len(entries) > 0 {
		return local
	}
	// Otherwise reuse desktop Orbit Play's existing Orbit Link identity when present.
	home, err := os.UserHomeDir()
	if err == nil {
		var desktopLink string
		switch runtime.GOOS {
		case "darwin":
			desktopLink = filepath.Join(home, "Library", "Application Support", "Orbit Play", "link")
		default:
			desktopLink = filepath.Join(home, ".config", "orbit-play", "link")
		}
		if entries, err := os.ReadDir(desktopLink); err == nil && len(entries) > 0 {
			return desktopLink
		}
	}
	return local
}

func (m *LinkManager) Available() bool {
	return m.binPath != ""
}

func (m *LinkManager) Start() error {
	m.mu.Lock()
	defer m.mu.Unlock()
	if m.cmd != nil && m.cmd.Process != nil && m.cmd.ProcessState == nil {
		return nil
	}
	if m.binPath == "" {
		return errors.New("orbit-link-node binary not found")
	}
	if err := os.MkdirAll(m.dataDir, 0o700); err != nil {
		return err
	}
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		return err
	}
	port := ln.Addr().(*net.TCPAddr).Port
	_ = ln.Close()

	cmd := exec.Command(m.binPath,
		"--data", m.dataDir,
		"--listen", fmt.Sprintf("127.0.0.1:%d", port),
		"--no-browser",
		"--exit-with-stdin",
	)
	stdin, err := cmd.StdinPipe()
	if err != nil {
		return err
	}
	cmd.Stdout = io.Discard
	cmd.Stderr = io.Discard
	if err := cmd.Start(); err != nil {
		_ = stdin.Close()
		return err
	}
	m.cmd = cmd
	m.stdin = stdin
	m.port = port
	m.started = time.Now()
	go func() {
		_ = cmd.Wait()
	}()

	deadline := time.Now().Add(10 * time.Second)
	for time.Now().Before(deadline) {
		if _, err := m.getStatusLocked(); err == nil {
			return nil
		}
		time.Sleep(100 * time.Millisecond)
	}
	m.stopLocked()
	return errors.New("orbit-link-node did not start in time")
}

func (m *LinkManager) Stop() {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.stopLocked()
}

func (m *LinkManager) stopLocked() {
	if m.stdin != nil {
		_ = m.stdin.Close()
		m.stdin = nil
	}
	if m.cmd != nil && m.cmd.Process != nil {
		_ = m.cmd.Process.Kill()
	}
	m.cmd = nil
	m.port = 0
}

func (m *LinkManager) getStatusLocked() (*LinkStatus, error) {
	if m.port == 0 {
		return nil, errors.New("not running")
	}
	client := &http.Client{Timeout: 4 * time.Second}
	resp, err := client.Get(fmt.Sprintf("http://127.0.0.1:%d/api/status", m.port))
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	var st LinkStatus
	if err := json.NewDecoder(resp.Body).Decode(&st); err != nil {
		return nil, err
	}
	return &st, nil
}

func (m *LinkManager) Status() (*LinkStatus, error) {
	if err := m.Start(); err != nil {
		return nil, err
	}
	m.mu.Lock()
	defer m.mu.Unlock()
	return m.getStatusLocked()
}

func (m *LinkManager) callPost(action string, payload any) (map[string]any, error) {
	if err := m.Start(); err != nil {
		return nil, err
	}
	m.mu.Lock()
	port := m.port
	m.mu.Unlock()

	raw, _ := json.Marshal(payload)
	client := &http.Client{Timeout: 15 * time.Second}
	resp, err := client.Post(fmt.Sprintf("http://127.0.0.1:%d/api/%s", port, action), "application/json", bytes.NewReader(raw))
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	var out map[string]any
	if err := json.NewDecoder(resp.Body).Decode(&out); err != nil {
		return nil, err
	}
	return out, nil
}

func (m *LinkManager) Join(server, code string) (*LinkStatus, error) {
	st, err := m.Status()
	if err != nil {
		return nil, err
	}
	if st.Configured {
		_, _ = m.callPost("leave", map[string]any{})
	}
	if server == "" {
		server = "https://link.orbitplay.dev"
	}
	res, err := m.callPost("setup", map[string]any{"server": server, "code": code})
	if err != nil {
		return nil, err
	}
	if ok, _ := res["ok"].(bool); !ok {
		return nil, errors.New("away code was rejected by Orbit Link server")
	}
	return m.Status()
}

func remotePlayForwarded(st *LinkStatus, peerKey string) (bool, []int) {
	need := map[string]bool{
		"tcp:9295":  true,
		"udp:9295":  true,
		"udp:9296":  true,
		"udp:9297":  true,
		"udp:9302":  true,
		"tcp:34179": true,
	}
	var failed []int
	for _, f := range st.Forwards {
		if f.Peer != peerKey {
			continue
		}
		k := fmt.Sprintf("%s:%d", f.Protocol, f.Port)
		if need[k] {
			delete(need, k)
			if f.Error != "" {
				failed = append(failed, f.Port)
			}
		}
	}
	return len(need) == 0, failed
}

func (m *LinkManager) ConnectRemotePlay(peerKey string, onProgress func(string)) error {
	if err := m.Start(); err != nil {
		return err
	}
	deadline := time.Now().Add(45 * time.Second)
	for {
		st, err := m.Status()
		if err != nil {
			return err
		}
		if !st.Configured {
			return errors.New("Orbit Link is not joined yet; enter an Away Code or turn on Play away from home in Orbit Play")
		}
		var target *LinkPeer
		for i := range st.Peers {
			p := &st.Peers[i]
			if peerKey != "" && p.Key == peerKey {
				target = p
				break
			}
			if peerKey == "" && p.Kind == "ps5" {
				target = p
				break
			}
		}
		if target != nil && target.Online && (target.Path == "direct" || target.Path == "relay") {
			if onProgress != nil {
				onProgress(fmt.Sprintf("Orbit Link 已连通 (%s)，正在映射 Remote Play 端口…", target.Path))
			}
			ok, failed := remotePlayForwarded(st, target.Key)
			if !ok {
				_, _ = m.callPost("add-forward", map[string]any{"peer": target.Key, "preset": "remote-play"})
				fwdDeadline := time.Now().Add(3 * time.Second)
				for time.Now().Before(fwdDeadline) {
					st, err = m.Status()
					if err != nil {
						return err
					}
					ok, failed = remotePlayForwarded(st, target.Key)
					if ok {
						break
					}
					time.Sleep(150 * time.Millisecond)
				}
			}
			if len(failed) > 0 || !ok {
				return fmt.Errorf("Remote Play port forward failed (ports %v already in use by another app?)", failed)
			}
			return nil
		}
		if st.Server.State == "removed" {
			return errors.New("this device was removed from your PS5's Orbit Link network")
		}
		if time.Now().After(deadline) {
			if target != nil && !target.Online {
				return errors.New("PS5 appears offline on Orbit Link (keep PS5 awake with orbit-play.elf running)")
			}
			return errors.New("timed out waiting for Orbit Link direct/relay path to PS5")
		}
		if onProgress != nil {
			msg := "正在通过 Orbit Link 中继服务器连接 PS5…"
			if target != nil && target.Online {
				msg = "已发现 PS5 在线，正在建立 P2P/Relay 隧道…"
			}
			onProgress(msg)
		}
		time.Sleep(500 * time.Millisecond)
	}
}

// ProbePS5LAN sends a fast PS5 UDP 9302 SRCH packet to detect if the console is directly reachable on LAN.
func ProbePS5LAN(host string, timeout time.Duration) bool {
	if host == "" || host == "127.0.0.1" || host == "localhost" {
		return false
	}
	conn, err := net.DialTimeout("udp", net.JoinHostPort(host, "9302"), timeout)
	if err != nil {
		return false
	}
	defer conn.Close()
	_ = conn.SetDeadline(time.Now().Add(timeout))
	_, err = conn.Write([]byte("SRCH * HTTP/1.1\r\ndevice-discovery-protocol-version:00030010\r\n\r\n"))
	if err != nil {
		return false
	}
	buf := make([]byte, 1024)
	n, err := conn.Read(buf)
	return err == nil && n > 0
}
