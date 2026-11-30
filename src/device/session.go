package main

// `run`: the device connection (device-protocol.md). The service connects with
// its device credential and the protocol versions it supports, is the MCP
// server of the connection, reports its status about once a minute, runs the
// tools the instance calls, and reconnects as the contract says.

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log"
	"math/rand/v2"
	"net/http"
	"os"
	"os/signal"
	"sync"
	"syscall"
	"time"
)

const (
	mcpVersion     = "2025-11-25"
	statusEvery    = 60 * time.Second
	idleLimit      = 3 * time.Minute
	firstBackoff   = time.Second
	lastBackoff    = 30 * time.Second
	replacedWait   = 60 * time.Second
	protocolWait   = time.Hour
	steadyDuration = time.Minute
	closeRevoked   = 4401
	closeReplaced  = 4409
	closeGoingAway = 1001
)

type rpcMessage struct {
	JSONRPC string          `json:"jsonrpc"`
	ID      json.RawMessage `json:"id,omitempty"`
	Method  string          `json:"method,omitempty"`
	Params  json.RawMessage `json:"params,omitempty"`
	Result  any             `json:"result,omitempty"`
	Error   *rpcError       `json:"error,omitempty"`
}

type rpcError struct {
	Code    int    `json:"code"`
	Message string `json:"message"`
}

type problem struct {
	Code              string `json:"code"`
	Title             string `json:"title"`
	InstanceVersion   string `json:"instance_version"`
	InstanceProtocols struct {
		Min int `json:"min"`
		Max int `json:"max"`
	} `json:"instance_protocols"`
}

func run() int {
	logger := log.New(os.Stderr, "", 0)
	configuration, credential, err := loadConfiguration()
	if err != nil {
		if errors.Is(err, os.ErrNotExist) {
			fmt.Fprintln(os.Stderr, "sibillo-device: this device is not paired: run sudo sibillo-device pair <instance URL>")
			return exitUnpaired
		}
		return fail("%v", err)
	}
	instance, err := instanceURL(configuration.Instance)
	if err != nil {
		return fail("%v", err)
	}
	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGTERM, syscall.SIGINT)
	defer stop()
	becomeSubreaper()
	forgetOutputs()
	go func() {
		for {
			select {
			case <-ctx.Done():
				return
			case <-time.After(time.Hour):
				forgetOutputs()
			}
		}
	}()
	backoff := firstBackoff
	for ctx.Err() == nil {
		started := time.Now()
		err := connectOnce(ctx, connectURL(instance), credential)
		if ctx.Err() != nil {
			break
		}
		wait := backoff
		var closed *closedError
		var refused *refusedError
		switch {
		case errors.As(err, &closed) && closed.code == closeRevoked,
			errors.As(err, &refused) && refused.status == http.StatusUnauthorized:
			writeState(state{Message: "This device was revoked: pair it again with sudo sibillo-device pair."})
			logger.Println("sibillo-device: this device was revoked on the instance; pair it again to reconnect")
			return exitRevoked
		case errors.As(err, &closed) && closed.code == closeReplaced:
			logger.Println("sibillo-device: another connection of this device replaced this one")
			wait = replacedWait
		case errors.As(err, &refused) && refused.status == http.StatusConflict:
			side, message := protocolRefusal(refused.body)
			writeState(state{NeedsUpdate: side, Message: message})
			logger.Println("sibillo-device: " + message)
			wait = protocolWait
		default:
			if err != nil {
				logger.Printf("sibillo-device: the device connection ended: %v", err)
			}
		}
		if time.Since(started) > steadyDuration {
			backoff = firstBackoff
		} else {
			backoff = min(backoff*2, lastBackoff)
		}
		// With jitter, so that the devices of a restarted instance do not come back at once.
		jittered := wait/2 + time.Duration(rand.Int64N(int64(wait/2)+1))
		select {
		case <-ctx.Done():
		case <-time.After(jittered):
		}
	}
	writeState(state{Message: "The service stopped."})
	return 0
}

// protocolRefusal says which side needs an update, from a refusal for the protocol version (DEV-014).
func protocolRefusal(body []byte) (string, string) {
	var refused problem
	_ = json.Unmarshal(body, &refused)
	low, high := refused.InstanceProtocols.Min, refused.InstanceProtocols.Max
	if high != 0 && high < ProtocolMin {
		return "instance", fmt.Sprintf(
			"The instance (version %s) speaks device protocol %d-%d, older than this device's %d-%d: update the instance.",
			refused.InstanceVersion, low, high, ProtocolMin, ProtocolMax)
	}
	return "device", fmt.Sprintf(
		"The instance (version %s) speaks device protocol %d-%d, newer than this device's %d-%d: update this device, with apt or dnf.",
		refused.InstanceVersion, low, high, ProtocolMin, ProtocolMax)
}

// session is one device connection.
type session struct {
	socket *websocket
	ctx    context.Context
	cancel context.CancelFunc
	once   sync.Once
	// Whether the instance declared the MCP Events extension, to receive device events (DEV-010).
	events bool
	polls  sync.Mutex
}

func connectOnce(parent context.Context, address string, credential string) error {
	headers := http.Header{}
	headers.Set("Authorization", "Bearer "+credential)
	headers.Set("Sibillo-Device-Protocols", fmt.Sprintf("%d-%d", ProtocolMin, ProtocolMax))
	headers.Set("User-Agent", "sibillo-device/"+Version)
	socket, err := dialWebSocket(parent, address, headers)
	if err != nil {
		return err
	}
	ctx, cancel := context.WithCancel(parent)
	current := &session{socket: socket, ctx: ctx, cancel: cancel}
	defer current.end(closeGoingAway)
	go func() {
		<-ctx.Done()
		current.end(closeGoingAway)
	}()
	writeState(state{
		Connected:       true,
		Since:           time.Now().UTC().Format(time.RFC3339),
		Protocol:        socket.headers.Get("Sibillo-Device-Protocol"),
		InstanceVersion: socket.headers.Get("Sibillo-Version"),
		Message:         "Connected.",
	})
	for {
		raw, err := socket.ReadMessage(idleLimit)
		if err != nil {
			writeState(state{Message: fmt.Sprintf("Disconnected: %v", err)})
			return err
		}
		var message rpcMessage
		if json.Unmarshal(raw, &message) != nil {
			continue
		}
		current.handle(message)
	}
}

func (s *session) end(code int) {
	s.once.Do(func() {
		s.cancel()
		s.socket.Close(code)
	})
}

func (s *session) send(message rpcMessage) {
	message.JSONRPC = "2.0"
	data, err := json.Marshal(message)
	if err == nil {
		_ = s.socket.WriteText(data)
	}
}

func (s *session) handle(message rpcMessage) {
	isRequest := len(message.ID) > 0 && message.Method != ""
	switch message.Method {
	case "initialize":
		var params struct {
			ProtocolVersion string `json:"protocolVersion"`
			Capabilities    struct {
				Extensions map[string]json.RawMessage `json:"extensions"`
			} `json:"capabilities"`
		}
		_ = json.Unmarshal(message.Params, &params)
		version := mcpVersion
		if params.ProtocolVersion != "" {
			version = params.ProtocolVersion
		}
		_, s.events = params.Capabilities.Extensions[eventsExtension]
		s.send(rpcMessage{ID: message.ID, Result: map[string]any{
			"protocolVersion": version,
			"capabilities": map[string]any{
				"tools":      map[string]any{},
				"extensions": map[string]any{eventsExtension: map[string]any{}},
			},
			"serverInfo": map[string]any{"name": "sibillo-device", "version": Version},
		}})
	case "notifications/initialized":
		go s.report()
		if s.events {
			go s.announce()
		}
	case "events/poll":
		if !s.events {
			s.send(rpcMessage{ID: message.ID, Error: &rpcError{Code: -32601, Message: "method not found"}})
			return
		}
		go func() {
			s.polls.Lock()
			defer s.polls.Unlock()
			answer, failed := pollAnswer(message.Params)
			if failed != nil {
				s.send(rpcMessage{ID: message.ID, Error: failed})
				return
			}
			s.send(rpcMessage{ID: message.ID, Result: answer})
		}()
	case "tools/list":
		listed := make([]map[string]any, 0, len(tools))
		for _, offered := range tools {
			listed = append(listed, map[string]any{
				"name": offered.name, "description": offered.description, "inputSchema": offered.schema,
			})
		}
		s.send(rpcMessage{ID: message.ID, Result: map[string]any{"tools": listed}})
	case "tools/call":
		go s.call(message)
	case "ping":
		s.send(rpcMessage{ID: message.ID, Result: map[string]any{}})
	default:
		if isRequest {
			s.send(rpcMessage{ID: message.ID, Error: &rpcError{Code: -32601, Message: "method not found"}})
		}
	}
}

func (s *session) call(message rpcMessage) {
	var params struct {
		Name      string          `json:"name"`
		Arguments json.RawMessage `json:"arguments"`
	}
	if err := json.Unmarshal(message.Params, &params); err != nil {
		s.send(rpcMessage{ID: message.ID, Error: &rpcError{Code: -32602, Message: "invalid params"}})
		return
	}
	called := findTool(params.Name)
	var result toolResult
	if called == nil {
		result = errorResult("this device has no tool %q", params.Name)
	} else {
		result = called.run(s.ctx, params.Arguments)
	}
	if s.ctx.Err() != nil {
		// The connection closed: the instance sends the call again on the next one.
		return
	}
	s.send(rpcMessage{ID: message.ID, Result: result})
}

// report sends the device status now and about once a minute (DEV-006).
func (s *session) report() {
	facts := newFacts()
	for {
		s.send(rpcMessage{Method: "notifications/sibillo/status", Params: mustJSON(facts.status())})
		// The instance's pong is a frame to read: a connection that answers nothing for idleLimit is dead.
		_ = s.socket.Ping()
		select {
		case <-s.ctx.Done():
			return
		case <-time.After(statusEvery):
		}
	}
}

// announce tells the instance when the spool holds an event newer than any it was told of (DEV-010).
func (s *session) announce() {
	told := ""
	for {
		if newest := newestQueued(); newest != "" && newest > told {
			s.send(rpcMessage{Method: "notifications/sibillo/events"})
			told = newest
		}
		select {
		case <-s.ctx.Done():
			return
		case <-time.After(spoolCheckEvery):
		}
	}
}

func mustJSON(value any) json.RawMessage {
	data, err := json.Marshal(value)
	if err != nil {
		return json.RawMessage("{}")
	}
	return data
}
