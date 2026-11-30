package main

// The device status (DEV-006, DEV-007), the state file, and `status`.

import (
	"bufio"
	"context"
	"encoding/json"
	"fmt"
	"os"
	"os/exec"
	"os/user"
	"path/filepath"
	"strconv"
	"strings"
	"syscall"
	"time"
)

// facts are what the status reports that does not change while the service runs, found once.
type facts struct {
	os      string
	account string
	sudo    bool
}

func newFacts() facts {
	return facts{os: osName(), account: accountName(), sudo: mayUseSudo()}
}

func (f facts) status() map[string]any {
	found := map[string]any{
		"kind":    "sibillo-device",
		"version": Version,
		"os":      f.os,
		"account": f.account,
		"sudo":    f.sudo,
	}
	if name, err := os.Hostname(); err == nil {
		found["hostname"] = name
	}
	if uptime, ok := uptimeSeconds(); ok {
		found["uptime_s"] = uptime
	}
	if free, ok := freeBytes(stateDir()); ok {
		found["disk_free_bytes"] = free
	}
	if temperature, ok := temperatureC(); ok {
		found["temperature_c"] = temperature
	}
	if queued, dropped, ok := spoolFacts(); ok {
		found["events_queued"] = queued
		found["events_dropped"] = dropped
	}
	return found
}

// osName is PRETTY_NAME of /etc/os-release.
func osName() string {
	file, err := os.Open("/etc/os-release")
	if err != nil {
		return "Linux"
	}
	defer file.Close()
	scanner := bufio.NewScanner(file)
	for scanner.Scan() {
		if value, ok := strings.CutPrefix(scanner.Text(), "PRETTY_NAME="); ok {
			if unquoted, err := strconv.Unquote(value); err == nil {
				return unquoted
			}
			return strings.Trim(value, `"'`)
		}
	}
	return "Linux"
}

func accountName() string {
	if current, err := user.Current(); err == nil {
		return current.Username
	}
	return strconv.Itoa(os.Getuid())
}

// mayUseSudo is whether the account may run sudo without a password; root needs none.
func mayUseSudo() bool {
	if os.Geteuid() == 0 {
		return false
	}
	if _, err := exec.LookPath("sudo"); err != nil {
		return false
	}
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	check := exec.CommandContext(ctx, "sudo", "-n", "true")
	check.Stdin, check.Stdout, check.Stderr = nil, nil, nil
	return check.Run() == nil
}

func uptimeSeconds() (int64, bool) {
	raw, err := os.ReadFile("/proc/uptime")
	if err != nil {
		return 0, false
	}
	fields := strings.Fields(string(raw))
	if len(fields) == 0 {
		return 0, false
	}
	seconds, err := strconv.ParseFloat(fields[0], 64)
	return int64(seconds), err == nil
}

// freeBytes is the space available on the file system of dir, or of its nearest parent that exists.
func freeBytes(dir string) (int64, bool) {
	for {
		var stat syscall.Statfs_t
		if err := syscall.Statfs(dir, &stat); err == nil {
			return int64(stat.Bavail) * int64(stat.Bsize), true
		}
		parent := filepath.Dir(dir)
		if parent == dir {
			return 0, false
		}
		dir = parent
	}
}

func temperatureC() (float64, bool) {
	raw, err := os.ReadFile("/sys/class/thermal/thermal_zone0/temp")
	if err != nil {
		return 0, false
	}
	milli, err := strconv.ParseFloat(strings.TrimSpace(string(raw)), 64)
	if err != nil {
		return 0, false
	}
	return milli / 1000, true
}

// state is the latest state of the connection, which `status` prints.
type state struct {
	Connected       bool   `json:"connected"`
	Since           string `json:"since,omitempty"`
	Protocol        string `json:"protocol,omitempty"`
	InstanceVersion string `json:"instance_version,omitempty"`
	NeedsUpdate     string `json:"needs_update,omitempty"`
	Message         string `json:"message"`
	At              string `json:"at"`
}

func writeState(current state) {
	current.At = time.Now().UTC().Format(time.RFC3339)
	data, err := json.MarshalIndent(current, "", "  ")
	if err != nil {
		return
	}
	if err := os.MkdirAll(stateDir(), 0o700); err != nil {
		return
	}
	_ = writeFileAtomically(filepath.Join(stateDir(), "state.json"), append(data, '\n'), 0o600)
}

func status() int {
	configuration, _, err := loadConfiguration()
	if err != nil {
		fmt.Println("This device is not paired: run sudo sibillo-device pair <instance URL>.")
		printEvents()
		return 0
	}
	fmt.Printf("Instance: %s\nDevice: %s (%s)\nAccount: %s\n", configuration.Instance, configuration.Name,
		configuration.DeviceID, configuredAccount())
	printEvents()
	raw, err := os.ReadFile(filepath.Join(stateDir(), "state.json"))
	if err != nil {
		fmt.Println("Connection: no state yet; is the service running? systemctl status sibillo-device")
		return 0
	}
	var current state
	if json.Unmarshal(raw, &current) != nil {
		fmt.Println("Connection: the state file cannot be read")
		return 0
	}
	if current.Connected {
		fmt.Printf("Connection: connected since %s, device protocol %s, instance %s\n", current.Since,
			current.Protocol, current.InstanceVersion)
	} else {
		fmt.Printf("Connection: not connected (%s)\n", current.At)
	}
	switch current.NeedsUpdate {
	case "device":
		fmt.Println("Update needed: this device. " + current.Message)
	case "instance":
		fmt.Println("Update needed: the instance. " + current.Message)
	default:
		if !current.Connected && current.Message != "" {
			fmt.Println(current.Message)
		}
	}
	return 0
}

// printEvents says how many device events wait in the spool, and how many were dropped (DEV-010).
func printEvents() {
	if queued, dropped, ok := spoolFacts(); ok {
		fmt.Printf("Events: %d queued, %d dropped because the queue was full\n", queued, dropped)
	}
}
