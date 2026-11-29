package main

// `pair`: a pairing code the user confirms in the app, and the device
// credential it gives (DEV-001, device-protocol.md).

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"time"
)

type pairingStarted struct {
	Code      string    `json:"code"`
	PollToken string    `json:"poll_token"`
	ExpiresAt time.Time `json:"expires_at"`
	IntervalS int       `json:"interval_s"`
}

type pairingClaimed struct {
	DeviceID   string `json:"device_id"`
	Name       string `json:"name"`
	Credential string `json:"credential"`
}

func pair(given string) int {
	if !needRoot("pair") {
		return exitFailed
	}
	instance, err := instanceURL(given)
	if err != nil {
		return fail("%v", err)
	}
	base := instance.String()
	client := &http.Client{Timeout: 30 * time.Second}
	hostname, _ := os.Hostname()
	if hostname == "" {
		hostname = "linux"
	}
	request := map[string]any{
		"hostname":  hostname,
		"os":        osName(),
		"version":   Version,
		"protocols": map[string]int{"min": ProtocolMin, "max": ProtocolMax},
	}
	status, body, err := post(client, base+"/v1/devices/pairings", request)
	if err != nil {
		return fail("the instance at %s cannot be reached: %v", base, err)
	}
	switch status {
	case http.StatusCreated:
	case http.StatusConflict:
		_, message := protocolRefusal(body)
		fmt.Fprintln(os.Stderr, "sibillo-device: "+message)
		return exitProtocol
	case http.StatusTooManyRequests:
		return fail("too many pairings were started from this address: try again later")
	default:
		return fail("the instance refused the pairing with HTTP %d", status)
	}
	var started pairingStarted
	if err := json.Unmarshal(body, &started); err != nil || started.Code == "" || started.PollToken == "" {
		return fail("the instance's answer to the pairing cannot be read")
	}
	fmt.Printf("Pairing code: %s\n", started.Code)
	fmt.Printf("Confirm it at %s/settings?section=devices\n", base)
	interval := time.Duration(max(started.IntervalS, 1)) * time.Second
	deadline := started.ExpiresAt.Add(time.Minute)
	for time.Now().Before(deadline) {
		time.Sleep(interval)
		status, body, err := post(client, base+"/v1/devices/pairings/claim", map[string]string{"poll_token": started.PollToken})
		if err != nil {
			continue
		}
		switch status {
		case http.StatusAccepted:
			continue
		case http.StatusOK:
			var claimed pairingClaimed
			if err := json.Unmarshal(body, &claimed); err != nil || claimed.Credential == "" {
				return fail("the instance's answer to the pairing cannot be read")
			}
			if err := savePairing(base, claimed); err != nil {
				return fail("the pairing cannot be written: %v", err)
			}
			fmt.Printf("Paired as %q.\n", claimed.Name)
			if systemdRuns() {
				if err := systemctl("enable", "sibillo-device"); err == nil {
					_ = systemctl("restart", "sibillo-device")
				}
			}
			return 0
		case http.StatusNotFound:
			fmt.Fprintln(os.Stderr, "sibillo-device: the code expired: run sibillo-device pair again")
			return exitFailed
		}
	}
	fmt.Fprintln(os.Stderr, "sibillo-device: the code expired: run sibillo-device pair again")
	return exitFailed
}

func savePairing(base string, claimed pairingClaimed) error {
	configuration, err := json.MarshalIndent(Configuration{Instance: base, DeviceID: claimed.DeviceID, Name: claimed.Name}, "", "  ")
	if err != nil {
		return err
	}
	if err := writeFileAtomically(filepath.Join(configDir(), credentialFile), []byte(claimed.Credential+"\n"), 0o600); err != nil {
		return err
	}
	return writeFileAtomically(filepath.Join(configDir(), configFile), append(configuration, '\n'), 0o644)
}

func post(client *http.Client, address string, body any) (int, []byte, error) {
	data, err := json.Marshal(body)
	if err != nil {
		return 0, nil, err
	}
	request, err := http.NewRequest(http.MethodPost, address, bytes.NewReader(data))
	if err != nil {
		return 0, nil, err
	}
	request.Header.Set("Content-Type", "application/json")
	request.Header.Set("User-Agent", "sibillo-device/"+Version)
	response, err := client.Do(request)
	if err != nil {
		return 0, nil, err
	}
	defer response.Body.Close()
	answer, err := io.ReadAll(io.LimitReader(response.Body, maxRefusalBytes))
	return response.StatusCode, answer, err
}
