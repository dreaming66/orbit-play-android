package main

import (
	"encoding/json"
	"os"
	"path/filepath"
	"runtime"
	"sync"
	"time"
)

type SavedConsole struct {
	ID           string `json:"id"`
	Name         string `json:"name"`
	Host         string `json:"host"`
	Target       string `json:"target"`
	PS5          bool   `json:"ps5"`
	RegistKey    string `json:"regist_key"`
	Morning      string `json:"morning"`
	LinkKey      string `json:"link_key,omitempty"`
	UpdatedAtUtc string `json:"updated_at"`
}

type PublicConsole struct {
	ID      string `json:"id"`
	Name    string `json:"name"`
	Host    string `json:"host"`
	Target  string `json:"target"`
	PS5     bool   `json:"ps5"`
	HasLink bool   `json:"has_link"`
}

type HostStore struct {
	mu       sync.RWMutex
	path     string
	consoles []SavedConsole
}

func NewHostStore(dataDir string) *HostStore {
	_ = os.MkdirAll(dataDir, 0o700)
	s := &HostStore{
		path: filepath.Join(dataDir, "hosts.json"),
	}
	s.load()
	return s
}

func (s *HostStore) load() {
	raw, err := os.ReadFile(s.path)
	if err != nil {
		return
	}
	var items []SavedConsole
	if json.Unmarshal(raw, &items) == nil {
		s.consoles = items
	}
}

func (s *HostStore) saveLocked() error {
	raw, err := json.MarshalIndent(s.consoles, "", "  ")
	if err != nil {
		return err
	}
	tmp := s.path + ".tmp"
	if err := os.WriteFile(tmp, raw, 0o600); err != nil {
		return err
	}
	return os.Rename(tmp, s.path)
}

func (s *HostStore) ListPublic() []PublicConsole {
	s.mu.RLock()
	defer s.mu.RUnlock()
	out := make([]PublicConsole, 0, len(s.consoles))
	for _, c := range s.consoles {
		out = append(out, PublicConsole{
			ID:      c.ID,
			Name:    c.Name,
			Host:    c.Host,
			Target:  c.Target,
			PS5:     c.PS5,
			HasLink: c.LinkKey != "",
		})
	}
	return out
}

func (s *HostStore) Get(id string) (SavedConsole, bool) {
	s.mu.RLock()
	defer s.mu.RUnlock()
	for _, c := range s.consoles {
		if c.ID == id {
			return c, true
		}
	}
	return SavedConsole{}, false
}

func (s *HostStore) Upsert(c SavedConsole) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	if c.UpdatedAtUtc == "" {
		c.UpdatedAtUtc = time.Now().UTC().Format(time.RFC3339)
	}
	if c.ID == "" {
		c.ID = c.Host
	}
	for i := range s.consoles {
		if s.consoles[i].ID == c.ID || s.consoles[i].Host == c.Host {
			s.consoles[i] = c
			return s.saveLocked()
		}
	}
	s.consoles = append(s.consoles, c)
	return s.saveLocked()
}

func (s *HostStore) Delete(id string) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	filtered := s.consoles[:0]
	for _, c := range s.consoles {
		if c.ID != id {
			filtered = append(filtered, c)
		}
	}
	s.consoles = filtered
	return s.saveLocked()
}

// ImportOrbitPlayState reads saved Orbit Play desktop pairings (read-only) when explicitly enabled or imported.
func (s *HostStore) ImportOrbitPlayState(explicitPath string) (int, error) {
	statePath := explicitPath
	if statePath == "" {
		home, err := os.UserHomeDir()
		if err != nil {
			return 0, err
		}
		switch runtime.GOOS {
		case "darwin":
			statePath = filepath.Join(home, "Library", "Application Support", "Orbit Play", "console.json")
		default:
			statePath = filepath.Join(home, ".config", "orbit-play", "console.json")
		}
	}
	var raw []byte
	var err error
	candidates := []string{statePath}
	if explicitPath == "" {
		dir := filepath.Dir(statePath)
		candidates = append(candidates, filepath.Join(dir, "state.json"), filepath.Join(dir, "settings.json"))
	}
	for _, cand := range candidates {
		raw, err = os.ReadFile(cand)
		if err == nil {
			break
		}
	}
	if err != nil {
		return 0, err
	}
	var parsed struct {
		Host        string `json:"host"`
		ConsoleName string `json:"console_name"`
		Link        *struct {
			Host  string `json:"host"`
			Key   string `json:"key"`
			Token string `json:"token"`
		} `json:"link"`
		Registration *struct {
			Host      string `json:"host"`
			Target    string `json:"target"`
			RegistKey string `json:"regist_key"`
			Morning   string `json:"morning"`
			Nickname  string `json:"nickname"`
			PS5       *bool  `json:"ps5"`
		} `json:"registration"`
		Registrations map[string]struct {
			Host      string `json:"host"`
			Target    string `json:"target"`
			RegistKey string `json:"regist_key"`
			Morning   string `json:"morning"`
			Nickname  string `json:"nickname"`
			PS5       *bool  `json:"ps5"`
		} `json:"registrations"`
	}
	if err := json.Unmarshal(raw, &parsed); err != nil {
		return 0, err
	}
	count := 0
	// Import secondary entries from registrations map first (keyed uniquely if same host has multiple profiles),
	// then import the active top-level registration last under ID=host so the active profile always wins.
	activeHost := ""
	activeRegKey := ""
	if parsed.Registration != nil {
		activeHost = parsed.Registration.Host
		if activeHost == "" {
			activeHost = parsed.Host
		}
		activeRegKey = parsed.Registration.RegistKey
	}
	for mapKey, r := range parsed.Registrations {
		if r.Host == "" || r.RegistKey == "" || r.Morning == "" {
			continue
		}
		// Skip duplicate inactive profile on the active host so we don't clobber or confuse the active one
		if r.Host == activeHost && activeRegKey != "" && r.RegistKey != activeRegKey {
			continue
		}
		name := r.Nickname
		if name == "" {
			name = "PS5"
		}
		ps5 := true
		if r.PS5 != nil {
			ps5 = *r.PS5
		}
		_ = mapKey
		if s.Upsert(SavedConsole{
			ID:        r.Host,
			Name:      name,
			Host:      r.Host,
			Target:    r.Target,
			PS5:       ps5,
			RegistKey: r.RegistKey,
			Morning:   r.Morning,
		}) == nil {
			count++
		}
	}
	if parsed.Registration != nil && parsed.Registration.RegistKey != "" && parsed.Registration.Morning != "" {
		host := activeHost
		name := parsed.Registration.Nickname
		if name == "" {
			name = parsed.ConsoleName
		}
		if name == "" {
			name = "PS5"
		}
		ps5 := true
		if parsed.Registration.PS5 != nil {
			ps5 = *parsed.Registration.PS5
		}
		linkKey := ""
		if parsed.Link != nil && (parsed.Link.Host == "" || parsed.Link.Host == host) {
			linkKey = parsed.Link.Key
		}
		if host != "" && s.Upsert(SavedConsole{
			ID:        host,
			Name:      name,
			Host:      host,
			Target:    parsed.Registration.Target,
			PS5:       ps5,
			RegistKey: parsed.Registration.RegistKey,
			Morning:   parsed.Registration.Morning,
			LinkKey:   linkKey,
		}) == nil {
			count++
		}
	}
	return count, nil
}
