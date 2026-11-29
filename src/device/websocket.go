package main

// A WebSocket client of RFC 6455, as the device connection needs it: one
// connection the device opens, text messages, the control frames, and closing
// with a code. Written here so that the service depends on the standard
// library only (ADR-0148).

import (
	"bufio"
	"context"
	"crypto/rand"
	"crypto/sha1" //nolint:gosec // RFC 6455 defines the handshake's accept key with SHA-1.
	"crypto/tls"
	"encoding/base64"
	"encoding/binary"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"strings"
	"sync"
	"time"
)

const (
	websocketGUID  = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
	opContinuation = 0x0
	opText         = 0x1
	opBinary       = 0x2
	opClose        = 0x8
	opPing         = 0x9
	opPong         = 0xA
	// The largest message the device accepts from the instance.
	maxMessageBytes = 64 << 20
	// The largest answer to a refused handshake that is read.
	maxRefusalBytes = 64 << 10
)

// closedError is a connection closed by the other side, with its code.
type closedError struct {
	code   int
	reason string
}

func (e *closedError) Error() string {
	return fmt.Sprintf("the connection was closed with %d %s", e.code, e.reason)
}

// refusedError is a handshake the server answered with something else than an upgrade.
type refusedError struct {
	status int
	body   []byte
}

func (e *refusedError) Error() string {
	return fmt.Sprintf("the instance refused the connection with HTTP %d", e.status)
}

type websocket struct {
	conn    net.Conn
	reader  *bufio.Reader
	writing sync.Mutex
	closing sync.Once
	headers http.Header
}

// dialWebSocket opens a WebSocket to address, a ws:// or wss:// URL, offering the subprotocol mcp.
func dialWebSocket(ctx context.Context, address string, headers http.Header) (*websocket, error) {
	target, err := url.Parse(address)
	if err != nil {
		return nil, err
	}
	host := target.Host
	if target.Port() == "" {
		if target.Scheme == "wss" {
			host = net.JoinHostPort(target.Hostname(), "443")
		} else {
			host = net.JoinHostPort(target.Hostname(), "80")
		}
	}
	dialer := &net.Dialer{Timeout: 20 * time.Second, KeepAlive: 30 * time.Second}
	var conn net.Conn
	switch target.Scheme {
	case "wss":
		tlsDialer := &tls.Dialer{
			NetDialer: dialer,
			Config:    &tls.Config{ServerName: target.Hostname(), MinVersion: tls.VersionTLS12},
		}
		conn, err = tlsDialer.DialContext(ctx, "tcp", host)
	case "ws":
		conn, err = dialer.DialContext(ctx, "tcp", host)
	default:
		return nil, fmt.Errorf("not a WebSocket address: %s", address)
	}
	if err != nil {
		return nil, err
	}
	socket, err := handshake(conn, target, headers)
	if err != nil {
		conn.Close()
		return nil, err
	}
	return socket, nil
}

func handshake(conn net.Conn, target *url.URL, headers http.Header) (*websocket, error) {
	nonce := make([]byte, 16)
	if _, err := rand.Read(nonce); err != nil {
		return nil, err
	}
	key := base64.StdEncoding.EncodeToString(nonce)
	path := target.RequestURI()
	var request strings.Builder
	fmt.Fprintf(&request, "GET %s HTTP/1.1\r\nHost: %s\r\n", path, target.Host)
	request.WriteString("Upgrade: websocket\r\nConnection: Upgrade\r\n")
	fmt.Fprintf(&request, "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Protocol: mcp\r\n", key)
	for name, values := range headers {
		for _, value := range values {
			if strings.ContainsAny(name+value, "\r\n") {
				return nil, errors.New("a header holds a line break")
			}
			fmt.Fprintf(&request, "%s: %s\r\n", name, value)
		}
	}
	request.WriteString("\r\n")
	if err := conn.SetDeadline(time.Now().Add(20 * time.Second)); err != nil {
		return nil, err
	}
	if _, err := io.WriteString(conn, request.String()); err != nil {
		return nil, err
	}
	reader := bufio.NewReader(conn)
	response, err := http.ReadResponse(reader, &http.Request{Method: http.MethodGet})
	if err != nil {
		return nil, err
	}
	if response.StatusCode != http.StatusSwitchingProtocols {
		body, _ := io.ReadAll(io.LimitReader(response.Body, maxRefusalBytes))
		response.Body.Close()
		return nil, &refusedError{status: response.StatusCode, body: body}
	}
	sum := sha1.Sum([]byte(key + websocketGUID)) //nolint:gosec // As RFC 6455 defines it.
	if response.Header.Get("Sec-WebSocket-Accept") != base64.StdEncoding.EncodeToString(sum[:]) ||
		!strings.EqualFold(response.Header.Get("Upgrade"), "websocket") {
		return nil, errors.New("the instance did not upgrade the connection to a WebSocket")
	}
	if response.Header.Get("Sec-WebSocket-Protocol") != "mcp" {
		return nil, errors.New("the instance did not accept the subprotocol mcp")
	}
	if err := conn.SetDeadline(time.Time{}); err != nil {
		return nil, err
	}
	return &websocket{conn: conn, reader: reader, headers: response.Header}, nil
}

// writeFrame sends one masked frame, as a client must.
func (w *websocket) writeFrame(opcode byte, payload []byte) error {
	w.writing.Lock()
	defer w.writing.Unlock()
	header := []byte{0x80 | opcode}
	length := len(payload)
	switch {
	case length < 126:
		header = append(header, 0x80|byte(length))
	case length <= 0xFFFF:
		header = append(header, 0x80|126)
		header = binary.BigEndian.AppendUint16(header, uint16(length))
	default:
		header = append(header, 0x80|127)
		header = binary.BigEndian.AppendUint64(header, uint64(length))
	}
	mask := make([]byte, 4)
	if _, err := rand.Read(mask); err != nil {
		return err
	}
	header = append(header, mask...)
	masked := make([]byte, length)
	for index, value := range payload {
		masked[index] = value ^ mask[index%4]
	}
	if err := w.conn.SetWriteDeadline(time.Now().Add(30 * time.Second)); err != nil {
		return err
	}
	if _, err := w.conn.Write(append(header, masked...)); err != nil {
		return err
	}
	return nil
}

// Ping asks the other side for a pong, which keeps the connection known to be alive.
func (w *websocket) Ping() error {
	return w.writeFrame(opPing, nil)
}

// WriteText sends one text message.
func (w *websocket) WriteText(message []byte) error {
	return w.writeFrame(opText, message)
}

// Close sends a close frame with code, once, and closes the connection.
func (w *websocket) Close(code int) {
	w.closing.Do(func() {
		payload := binary.BigEndian.AppendUint16(nil, uint16(code))
		_ = w.writeFrame(opClose, payload)
		_ = w.conn.Close()
	})
}

// ReadMessage returns the next text or binary message, answering pings, until the connection closes. idle is
// how long the connection may stay silent.
func (w *websocket) ReadMessage(idle time.Duration) ([]byte, error) {
	var message []byte
	var started bool
	for {
		if err := w.conn.SetReadDeadline(time.Now().Add(idle)); err != nil {
			return nil, err
		}
		fin, opcode, payload, err := w.readFrame()
		if err != nil {
			return nil, err
		}
		switch opcode {
		case opPing:
			if err := w.writeFrame(opPong, payload); err != nil {
				return nil, err
			}
			continue
		case opPong:
			continue
		case opClose:
			closed := &closedError{code: 1005}
			if len(payload) >= 2 {
				closed.code = int(binary.BigEndian.Uint16(payload))
				closed.reason = string(payload[2:])
			}
			w.Close(closed.code)
			return nil, closed
		case opText, opBinary:
			if started {
				return nil, errors.New("a new message began before the last one ended")
			}
			started = true
			message = payload
		case opContinuation:
			if !started {
				return nil, errors.New("a continuation without a message")
			}
			message = append(message, payload...)
		default:
			return nil, fmt.Errorf("an unknown WebSocket opcode %d", opcode)
		}
		if len(message) > maxMessageBytes {
			return nil, errors.New("a message larger than the device accepts")
		}
		if fin {
			return message, nil
		}
	}
}

func (w *websocket) readFrame() (bool, byte, []byte, error) {
	head := make([]byte, 2)
	if _, err := io.ReadFull(w.reader, head); err != nil {
		return false, 0, nil, err
	}
	fin := head[0]&0x80 != 0
	if head[0]&0x70 != 0 {
		return false, 0, nil, errors.New("a frame with reserved bits set")
	}
	opcode := head[0] & 0x0F
	if head[1]&0x80 != 0 {
		return false, 0, nil, errors.New("the instance masked a frame")
	}
	length := uint64(head[1] & 0x7F)
	switch length {
	case 126:
		extended := make([]byte, 2)
		if _, err := io.ReadFull(w.reader, extended); err != nil {
			return false, 0, nil, err
		}
		length = uint64(binary.BigEndian.Uint16(extended))
	case 127:
		extended := make([]byte, 8)
		if _, err := io.ReadFull(w.reader, extended); err != nil {
			return false, 0, nil, err
		}
		length = binary.BigEndian.Uint64(extended)
	}
	if length > maxMessageBytes {
		return false, 0, nil, errors.New("a frame larger than the device accepts")
	}
	payload := make([]byte, length)
	if _, err := io.ReadFull(w.reader, payload); err != nil {
		return false, 0, nil, err
	}
	return fin, opcode, payload, nil
}
