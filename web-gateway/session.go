package main

import (
	"encoding/json"
	"log"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"github.com/gorilla/websocket"
	"github.com/pion/ice/v4"
	"github.com/pion/rtcp"
	"github.com/pion/webrtc/v4"
	"github.com/pion/webrtc/v4/pkg/media"
)

type GatewayConfig struct {
	STUNServers []string
	PublicIP    string
	UDPMux      ice.UDPMux
	TCPMux      ice.TCPMux
}

type GatewaySession struct {
	ws          *websocket.Conn
	wsMu        sync.Mutex
	pc          *webrtc.PeerConnection
	videoTrack  *webrtc.TrackLocalStaticSample
	audioTrack  *webrtc.TrackLocalStaticSample
	controlDC   *webrtc.DataChannel
	controlMu   sync.RWMutex
	bridge      *BridgeSession
	cfg         GatewayConfig
	store       *HostStore
	linkMgr     *LinkManager

	lastVideoAt   int64
	audioDuration time.Duration
	videoFrames   uint64
	audioFrames   uint64
	closed        atomic.Bool
}

func NewGatewaySession(ws *websocket.Conn, store *HostStore, linkMgr *LinkManager, cfg GatewayConfig) *GatewaySession {
	return &GatewaySession{
		ws:            ws,
		store:         store,
		linkMgr:       linkMgr,
		cfg:           cfg,
		audioDuration: 10 * time.Millisecond,
	}
}

func (s *GatewaySession) sendWS(v any) {
	if s.closed.Load() {
		return
	}
	raw, err := json.Marshal(v)
	if err != nil {
		return
	}
	s.wsMu.Lock()
	defer s.wsMu.Unlock()
	if s.ws != nil {
		_ = s.ws.SetWriteDeadline(time.Now().Add(5 * time.Second))
		_ = s.ws.WriteMessage(websocket.TextMessage, raw)
	}
}

func (s *GatewaySession) sendControlJSON(v any) {
	if s.closed.Load() {
		return
	}
	raw, err := json.Marshal(v)
	if err != nil {
		return
	}
	s.controlMu.RLock()
	dc := s.controlDC
	s.controlMu.RUnlock()
	if dc != nil && dc.ReadyState() == webrtc.DataChannelStateOpen {
		_ = dc.SendText(string(raw))
	} else {
		s.sendWS(v)
	}
}

func (s *GatewaySession) sendControlBinary(pkt []byte) {
	if s.closed.Load() {
		return
	}
	s.controlMu.RLock()
	dc := s.controlDC
	s.controlMu.RUnlock()
	if dc != nil && dc.ReadyState() == webrtc.DataChannelStateOpen {
		_ = dc.Send(pkt)
	}
}

func (s *GatewaySession) setupPeerConnection(iceServers []webrtc.ICEServer) error {
	se := webrtc.SettingEngine{}
	if s.cfg.PublicIP != "" {
		se.SetNAT1To1IPs([]string{s.cfg.PublicIP}, webrtc.ICECandidateTypeHost)
	}
	if s.cfg.UDPMux != nil {
		se.SetICEUDPMux(s.cfg.UDPMux)
	}
	if s.cfg.TCPMux != nil {
		se.SetICETCPMux(s.cfg.TCPMux)
		se.SetNetworkTypes([]webrtc.NetworkType{
			webrtc.NetworkTypeUDP4,
			webrtc.NetworkTypeUDP6,
			webrtc.NetworkTypeTCP4,
			webrtc.NetworkTypeTCP6,
		})
	}
	m := &webrtc.MediaEngine{}
	if err := m.RegisterCodec(webrtc.RTPCodecParameters{
		RTPCodecCapability: webrtc.RTPCodecCapability{
			MimeType:    webrtc.MimeTypeH264,
			ClockRate:   90000,
			SDPFmtpLine: "level-asymmetry-allowed=1;packetization-mode=1;profile-level-id=42e01f",
		},
		PayloadType: 96,
	}, webrtc.RTPCodecTypeVideo); err != nil {
		return err
	}
	if err := m.RegisterCodec(webrtc.RTPCodecParameters{
		RTPCodecCapability: webrtc.RTPCodecCapability{
			MimeType:    webrtc.MimeTypeH265,
			ClockRate:   90000,
			SDPFmtpLine: "profile-id=1",
		},
		PayloadType: 98,
	}, webrtc.RTPCodecTypeVideo); err != nil {
		return err
	}
	if err := m.RegisterCodec(webrtc.RTPCodecParameters{
		RTPCodecCapability: webrtc.RTPCodecCapability{
			MimeType:    webrtc.MimeTypeOpus,
			ClockRate:   48000,
			Channels:    2,
			SDPFmtpLine: "minptime=10;useinbandfec=1",
		},
		PayloadType: 111,
	}, webrtc.RTPCodecTypeAudio); err != nil {
		return err
	}

	api := webrtc.NewAPI(webrtc.WithSettingEngine(se), webrtc.WithMediaEngine(m))
	pc, err := api.NewPeerConnection(webrtc.Configuration{ICEServers: iceServers})
	if err != nil {
		return err
	}
	s.pc = pc

	videoTrack, err := webrtc.NewTrackLocalStaticSample(
		webrtc.RTPCodecCapability{MimeType: webrtc.MimeTypeH264, ClockRate: 90000},
		"video",
		"orbit-ps5",
	)
	if err != nil {
		return err
	}
	s.videoTrack = videoTrack
	videoSender, err := pc.AddTrack(videoTrack)
	if err != nil {
		return err
	}

	audioTrack, err := webrtc.NewTrackLocalStaticSample(
		webrtc.RTPCodecCapability{MimeType: webrtc.MimeTypeOpus, ClockRate: 48000, Channels: 2},
		"audio",
		"orbit-ps5",
	)
	if err != nil {
		return err
	}
	s.audioTrack = audioTrack
	audioSender, err := pc.AddTrack(audioTrack)
	if err != nil {
		return err
	}

	go s.consumeRTCP(videoSender, true)
	go s.consumeRTCP(audioSender, false)

	pc.OnICECandidate(func(c *webrtc.ICECandidate) {
		if c == nil {
			return
		}
		s.sendWS(map[string]any{
			"type":      "candidate",
			"candidate": c.ToJSON(),
		})
	})

	pc.OnConnectionStateChange(func(state webrtc.PeerConnectionState) {
		s.sendWS(map[string]any{
			"type":  "webrtc_state",
			"state": state.String(),
		})
		if state == webrtc.PeerConnectionStateFailed || state == webrtc.PeerConnectionStateClosed {
			s.stopBridge()
		}
	})

	pc.OnDataChannel(func(dc *webrtc.DataChannel) {
		switch dc.Label() {
		case "input":
			dc.OnMessage(func(msg webrtc.DataChannelMessage) {
				if msg.IsString || s.bridge == nil {
					return
				}
				s.bridge.SetControllerBinary(msg.Data)
			})
		case "control":
			s.controlMu.Lock()
			s.controlDC = dc
			s.controlMu.Unlock()
			dc.OnMessage(func(msg webrtc.DataChannelMessage) {
				if !msg.IsString {
					return
				}
				var payload struct {
					Type string `json:"type"`
					Pin  string `json:"pin"`
				}
				if json.Unmarshal(msg.Data, &payload) != nil {
					return
				}
				switch payload.Type {
				case "idr":
					if s.bridge != nil {
						s.bridge.RequestIDR()
					}
				case "pin":
					if s.bridge != nil && payload.Pin != "" {
						s.bridge.SendPIN(payload.Pin)
					}
				}
			})
		}
	})
	return nil
}

func (s *GatewaySession) consumeRTCP(sender *webrtc.RTPSender, requestIDROnPLI bool) {
	buf := make([]byte, 1500)
	for !s.closed.Load() {
		n, _, err := sender.Read(buf)
		if err != nil {
			return
		}
		if !requestIDROnPLI {
			continue
		}
		pkts, err := rtcp.Unmarshal(buf[:n])
		if err != nil {
			continue
		}
		for _, pkt := range pkts {
			switch pkt.(type) {
			case *rtcp.PictureLossIndication, *rtcp.FullIntraRequest:
				if s.bridge != nil {
					s.bridge.RequestIDR()
				}
			}
		}
	}
}

func (s *GatewaySession) onVideoFrame(data []byte) {
	if s.closed.Load() || s.videoTrack == nil || len(data) == 0 {
		return
	}
	now := time.Now().UnixNano()
	prev := atomic.SwapInt64(&s.lastVideoAt, now)
	dur := 16667 * time.Microsecond
	if prev > 0 {
		d := time.Duration(now - prev)
		if d > 2*time.Millisecond && d < 100*time.Millisecond {
			dur = d
		}
	}
	atomic.AddUint64(&s.videoFrames, 1)
	_ = s.videoTrack.WriteSample(media.Sample{
		Data:     data,
		Duration: dur,
	})
}

func (s *GatewaySession) onAudioHeader(channels, rate, frameSize int) {
	if rate > 0 && frameSize > 0 {
		s.audioDuration = time.Duration(frameSize) * time.Second / time.Duration(rate)
	}
	log.Printf("audio stream info: channels=%d rate=%d frame_size=%d", channels, rate, frameSize)
}

func (s *GatewaySession) onAudioFrame(data []byte) {
	if s.closed.Load() || s.audioTrack == nil || len(data) == 0 {
		return
	}
	atomic.AddUint64(&s.audioFrames, 1)
	_ = s.audioTrack.WriteSample(media.Sample{
		Data:     data,
		Duration: s.audioDuration,
	})
}

func (s *GatewaySession) HandleLoop() {
	defer s.Close()
	for {
		_, msgBytes, err := s.ws.ReadMessage()
		if err != nil {
			return
		}
		var env struct {
			Type      string                   `json:"type"`
			SDP       string                   `json:"sdp"`
			Candidate *webrtc.ICECandidateInit `json:"candidate"`
			HostID    string                   `json:"host_id"`
			Route     string                   `json:"route"`
			Width     int                      `json:"width"`
			Height    int                      `json:"height"`
			FPS       int                      `json:"fps"`
			Bitrate   int                      `json:"bitrate"`
			Codec     string                   `json:"codec"`
			Pin       string                   `json:"pin"`
		}
		if err := json.Unmarshal(msgBytes, &env); err != nil {
			continue
		}
		switch env.Type {
		case "offer":
			go func() {
				if err := s.handleOffer(env.SDP, env.HostID, env.Route, env.Width, env.Height, env.FPS, env.Bitrate, env.Codec); err != nil {
					s.sendWS(map[string]any{"type": "error", "msg": err.Error()})
				}
			}()
		case "candidate":
			if s.pc != nil && env.Candidate != nil {
				_ = s.pc.AddICECandidate(*env.Candidate)
			}
		case "pin":
			if s.bridge != nil && env.Pin != "" {
				s.bridge.SendPIN(env.Pin)
			}
		case "idr":
			if s.bridge != nil {
				s.bridge.RequestIDR()
			}
		case "stop":
			s.stopBridge()
		}
	}
}

func (s *GatewaySession) handleOffer(sdp, hostID, route string, width, height, fps, bitrate int, codecStr string) error {
	s.stopBridge()
	if s.pc != nil {
		_ = s.pc.Close()
		s.pc = nil
	}

	console, ok := s.store.Get(hostID)
	if !ok {
		return errMsg("console not found; pair or import a PS5 first")
	}

	connectHost := console.Host
	useAway := route == "away"
	if route == "" || route == "auto" {
		if console.Host == "127.0.0.1" {
			useAway = console.LinkKey != ""
		} else if !ProbePS5LAN(console.Host, 900*time.Millisecond) && s.linkMgr != nil && s.linkMgr.Available() {
			useAway = true
		}
	}
	if useAway {
		if s.linkMgr == nil || !s.linkMgr.Available() {
			return errMsg("PS5 not reachable on LAN and orbit-link-node binary is missing")
		}
		s.sendWS(map[string]any{"type": "progress", "msg": "内网直连超时，正在通过 Orbit Link 中继建立隧道…"})
		if err := s.linkMgr.ConnectRemotePlay(console.LinkKey, func(msg string) {
			s.sendWS(map[string]any{"type": "progress", "msg": msg})
		}); err != nil {
			return err
		}
		connectHost = "127.0.0.1"
	}

	var iceServers []webrtc.ICEServer
	if len(s.cfg.STUNServers) > 0 {
		iceServers = append(iceServers, webrtc.ICEServer{URLs: s.cfg.STUNServers})
	}
	if err := s.setupPeerConnection(iceServers); err != nil {
		return err
	}

	if err := s.pc.SetRemoteDescription(webrtc.SessionDescription{
		Type: webrtc.SDPTypeOffer,
		SDP:  sdp,
	}); err != nil {
		return err
	}

	answer, err := s.pc.CreateAnswer(nil)
	if err != nil {
		return err
	}
	if err := s.pc.SetLocalDescription(answer); err != nil {
		return err
	}

	codec := 0 // H264 default for WebRTC RTP compatibility
	if strings.EqualFold(codecStr, "hevc") && strings.Contains(answer.SDP, "H265") {
		codec = 1
	}
	if width <= 0 || height <= 0 {
		width, height = 1280, 720
	}
	if fps <= 0 {
		fps = 60
	}
	if bitrate <= 0 {
		bitrate = 12000
	}

	bridge, err := StartBridgeSession(s, connectHost, console.RegistKey, console.Morning, width, height, fps, bitrate, codec)
	if err != nil {
		return err
	}
	s.bridge = bridge

	s.sendWS(map[string]any{
		"type": "answer",
		"sdp":  s.pc.LocalDescription().SDP,
	})
	return nil
}

type errMsg string

func (e errMsg) Error() string { return string(e) }

func (s *GatewaySession) stopBridge() {
	if s.bridge != nil {
		b := s.bridge
		s.bridge = nil
		b.Stop()
	}
}

func (s *GatewaySession) Close() {
	if s.closed.Swap(true) {
		return
	}
	s.stopBridge()
	if s.pc != nil {
		_ = s.pc.Close()
		s.pc = nil
	}
}
