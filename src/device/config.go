package main

// The configuration, the credential and the state directory (device-service.md).

import (
	"encoding/json"
	"errors"
	"fmt"
	"net"
	"net/url"
	"os"
	"path/filepath"
	"strings"
)

const (
	defaultConfigDir = "/etc/sibillo-device"
	defaultStateDir  = "/var/lib/sibillo-device"
	configFile       = "config.json"
	credentialFile   = "credential"
)

// Configuration is what pairing writes.
type Configuration struct {
	Instance string `json:"instance"`
	DeviceID string `json:"device_id"`
	Name     string `json:"name"`
}

func configDir() string {
	if dir := os.Getenv("SIBILLO_DEVICE_CONFIG_DIR"); dir != "" {
		return dir
	}
	return defaultConfigDir
}

func stateDir() string {
	if dir := os.Getenv("SIBILLO_DEVICE_STATE_DIR"); dir != "" {
		return dir
	}
	if dirs := os.Getenv("STATE_DIRECTORY"); dirs != "" {
		return strings.Split(dirs, ":")[0]
	}
	return defaultStateDir
}

// loadConfiguration reads what pairing wrote; an error that is os.ErrNotExist means the device is not paired.
func loadConfiguration() (Configuration, string, error) {
	var found Configuration
	raw, err := os.ReadFile(filepath.Join(configDir(), configFile))
	if err != nil {
		return found, "", err
	}
	if err := json.Unmarshal(raw, &found); err != nil {
		return found, "", fmt.Errorf("%s is not valid: %w", configFile, err)
	}
	if _, err := instanceURL(found.Instance); err != nil {
		return found, "", err
	}
	credential, err := readCredential()
	if err != nil {
		return found, "", err
	}
	return found, credential, nil
}

// readCredential reads the device credential: the one systemd hands the service, else the configuration's.
func readCredential() (string, error) {
	path := filepath.Join(configDir(), credentialFile)
	if dir := os.Getenv("CREDENTIALS_DIRECTORY"); dir != "" {
		if _, err := os.Stat(filepath.Join(dir, credentialFile)); err == nil {
			path = filepath.Join(dir, credentialFile)
		}
	}
	raw, err := os.ReadFile(path)
	if err != nil {
		return "", err
	}
	credential := strings.TrimSpace(string(raw))
	if credential == "" {
		return "", errors.New("the device credential is empty")
	}
	return credential, nil
}

// writeFileAtomically writes a file under a temporary name and renames it into place.
func writeFileAtomically(path string, data []byte, mode os.FileMode) error {
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		return err
	}
	temporary, err := os.CreateTemp(filepath.Dir(path), ".sibillo-device-*")
	if err != nil {
		return err
	}
	defer os.Remove(temporary.Name())
	if err := temporary.Chmod(mode); err != nil {
		temporary.Close()
		return err
	}
	if _, err := temporary.Write(data); err != nil {
		temporary.Close()
		return err
	}
	if err := temporary.Close(); err != nil {
		return err
	}
	return os.Rename(temporary.Name(), path)
}

// instanceURL checks the URL of an instance: https, or http on a loopback host only.
func instanceURL(given string) (*url.URL, error) {
	parsed, err := url.Parse(strings.TrimRight(strings.TrimSpace(given), "/"))
	if err != nil || parsed.Host == "" {
		return nil, fmt.Errorf("%q is not the URL of an instance, such as https://sibillo.example", given)
	}
	if parsed.User != nil || parsed.RawQuery != "" || parsed.Fragment != "" || (parsed.Path != "" && parsed.Path != "/") {
		return nil, fmt.Errorf("%q must be the instance's address alone, such as https://sibillo.example", given)
	}
	parsed.Path = ""
	switch parsed.Scheme {
	case "https":
		return parsed, nil
	case "http":
		if loopback(parsed.Hostname()) {
			return parsed, nil
		}
	}
	return nil, fmt.Errorf("the instance must be reached over https, as in https://%s", parsed.Host)
}

func loopback(host string) bool {
	if host == "localhost" {
		return true
	}
	address := net.ParseIP(host)
	return address != nil && address.IsLoopback()
}

// connectURL is the device connection's address on the instance.
func connectURL(instance *url.URL) string {
	scheme := "wss"
	if instance.Scheme == "http" {
		scheme = "ws"
	}
	return fmt.Sprintf("%s://%s/v1/devices/connect", scheme, instance.Host)
}
