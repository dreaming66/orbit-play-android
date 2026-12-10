package main

import (
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"crypto/subtle"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"encoding/pem"
	"math/big"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"time"
)

const sessionCookieName = "orbit_web_session"

type AuthManager struct {
	passwordHash [32]byte
	enabled      bool
	hmacSecret   []byte

	mu       sync.Mutex
	failures map[string]failRecord
}

type failRecord struct {
	count       int
	blockedUntil time.Time
}

func NewAuthManager(dataDir, password string) *AuthManager {
	a := &AuthManager{
		failures: make(map[string]failRecord),
	}
	trimmed := strings.TrimSpace(password)
	if trimmed != "" {
		a.enabled = true
		a.passwordHash = sha256.Sum256([]byte(trimmed))
	}
	a.hmacSecret = loadOrCreateSecret(filepath.Join(dataDir, "session.secret"))
	return a
}

func loadOrCreateSecret(path string) []byte {
	if raw, err := os.ReadFile(path); err == nil {
		if decoded, err := hex.DecodeString(strings.TrimSpace(string(raw))); err == nil && len(decoded) >= 32 {
			return decoded
		}
	}
	buf := make([]byte, 32)
	_, _ = rand.Read(buf)
	_ = os.MkdirAll(filepath.Dir(path), 0o700)
	_ = os.WriteFile(path, []byte(hex.EncodeToString(buf)), 0o600)
	return buf
}

func (a *AuthManager) Enabled() bool {
	return a.enabled
}

func (a *AuthManager) VerifyPassword(clientIP, candidate string) (ok bool, retryAfterSec int) {
	if !a.enabled {
		return true, 0
	}
	now := time.Now()
	a.mu.Lock()
	rec := a.failures[clientIP]
	if now.Before(rec.blockedUntil) {
		sec := int(rec.blockedUntil.Sub(now).Seconds()) + 1
		a.mu.Unlock()
		return false, sec
	}
	a.mu.Unlock()

	candHash := sha256.Sum256([]byte(strings.TrimSpace(candidate)))
	match := subtle.ConstantTimeCompare(a.passwordHash[:], candHash[:]) == 1

	a.mu.Lock()
	defer a.mu.Unlock()
	if match {
		delete(a.failures, clientIP)
		return true, 0
	}
	rec.count++
	if rec.count >= 5 {
		rec.blockedUntil = now.Add(30 * time.Second)
		rec.count = 0
	}
	a.failures[clientIP] = rec
	return false, 0
}

func (a *AuthManager) IssueSessionToken(ttl time.Duration) string {
	exp := time.Now().Add(ttl).Unix()
	payload, _ := json.Marshal(struct {
		Exp int64 `json:"exp"`
	}{Exp: exp})
	b64 := base64.RawURLEncoding.EncodeToString(payload)
	mac := hmac.New(sha256.New, a.hmacSecret)
	mac.Write([]byte(b64))
	sig := base64.RawURLEncoding.EncodeToString(mac.Sum(nil))
	return b64 + "." + sig
}

func (a *AuthManager) VerifyToken(token string) bool {
	if !a.enabled {
		return true
	}
	parts := strings.Split(token, ".")
	if len(parts) != 2 {
		return false
	}
	mac := hmac.New(sha256.New, a.hmacSecret)
	mac.Write([]byte(parts[0]))
	expectedSig := mac.Sum(nil)
	gotSig, err := base64.RawURLEncoding.DecodeString(parts[1])
	if err != nil || subtle.ConstantTimeCompare(expectedSig, gotSig) != 1 {
		return false
	}
	raw, err := base64.RawURLEncoding.DecodeString(parts[0])
	if err != nil {
		return false
	}
	var claims struct {
		Exp int64 `json:"exp"`
	}
	if json.Unmarshal(raw, &claims) != nil {
		return false
	}
	return time.Now().Unix() < claims.Exp
}

func (a *AuthManager) IsAuthenticated(r *http.Request) bool {
	if !a.enabled {
		return true
	}
	c, err := r.Cookie(sessionCookieName)
	if err == nil && a.VerifyToken(c.Value) {
		return true
	}
	return false
}

func (a *AuthManager) SetCookie(w http.ResponseWriter, r *http.Request, ttl time.Duration) {
	http.SetCookie(w, &http.Cookie{
		Name:     sessionCookieName,
		Value:    a.IssueSessionToken(ttl),
		Path:     "/",
		MaxAge:   int(ttl.Seconds()),
		HttpOnly: true,
		SameSite: http.SameSiteLaxMode,
		Secure:   r.TLS != nil || strings.EqualFold(r.Header.Get("X-Forwarded-Proto"), "https"),
	})
}

func (a *AuthManager) ClearCookie(w http.ResponseWriter, r *http.Request) {
	http.SetCookie(w, &http.Cookie{
		Name:     sessionCookieName,
		Value:    "",
		Path:     "/",
		MaxAge:   -1,
		HttpOnly: true,
		SameSite: http.SameSiteLaxMode,
		Secure:   r.TLS != nil || strings.EqualFold(r.Header.Get("X-Forwarded-Proto"), "https"),
	})
}

func (a *AuthManager) RequireAuth(next http.HandlerFunc) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		if !a.IsAuthenticated(r) {
			writeJSON(w, http.StatusUnauthorized, map[string]any{"error": "authentication required", "auth_required": true})
			return
		}
		next(w, r)
	}
}

func ClientIP(r *http.Request) string {
	host, _, err := net.SplitHostPort(r.RemoteAddr)
	if err != nil {
		return r.RemoteAddr
	}
	return host
}

// EnsureAutoTLS creates a self-signed ECDSA P-256 certificate in dataDir/tls when needed for WebHID HTTPS.
func EnsureAutoTLS(dataDir, publicIP string) (certPath, keyPath string, err error) {
	tlsDir := filepath.Join(dataDir, "tls")
	if err := os.MkdirAll(tlsDir, 0o700); err != nil {
		return "", "", err
	}
	certPath = filepath.Join(tlsDir, "cert.pem")
	keyPath = filepath.Join(tlsDir, "key.pem")
	if _, err := os.Stat(certPath); err == nil {
		if _, err2 := os.Stat(keyPath); err2 == nil {
			return certPath, keyPath, nil
		}
	}

	priv, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		return "", "", err
	}
	serial, _ := rand.Int(rand.Reader, new(big.Int).Lsh(big.NewInt(1), 62))
	tmpl := x509.Certificate{
		SerialNumber: serial,
		Subject:      pkix.Name{CommonName: "Orbit Play Web Gateway"},
		NotBefore:    time.Now().Add(-time.Hour),
		NotAfter:     time.Now().Add(10 * 365 * 24 * time.Hour),
		KeyUsage:     x509.KeyUsageKeyEncipherment | x509.KeyUsageDigitalSignature,
		ExtKeyUsage:  []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth},
		IPAddresses:  []net.IP{net.ParseIP("127.0.0.1"), net.ParseIP("::1")},
		DNSNames:     []string{"localhost"},
	}
	if publicIP != "" {
		if ip := net.ParseIP(publicIP); ip != nil {
			tmpl.IPAddresses = append(tmpl.IPAddresses, ip)
		} else {
			tmpl.DNSNames = append(tmpl.DNSNames, publicIP)
		}
	}

	derBytes, err := x509.CreateCertificate(rand.Reader, &tmpl, &tmpl, &priv.PublicKey, priv)
	if err != nil {
		return "", "", err
	}
	certOut, err := os.OpenFile(certPath, os.O_WRONLY|os.O_CREATE|os.O_TRUNC, 0o600)
	if err != nil {
		return "", "", err
	}
	_ = pem.Encode(certOut, &pem.Block{Type: "CERTIFICATE", Bytes: derBytes})
	_ = certOut.Close()

	keyBytes, err := x509.MarshalECPrivateKey(priv)
	if err != nil {
		return "", "", err
	}
	keyOut, err := os.OpenFile(keyPath, os.O_WRONLY|os.O_CREATE|os.O_TRUNC, 0o600)
	if err != nil {
		return "", "", err
	}
	_ = pem.Encode(keyOut, &pem.Block{Type: "EC PRIVATE KEY", Bytes: keyBytes})
	_ = keyOut.Close()
	return certPath, keyPath, nil
}
