package main

// `install`, `uninstall` and `configure`: the files the packages install, and
// the account the service runs as (DEV-007, DEV-012, device-service.md).

import (
	"errors"
	"fmt"
	"io"
	"os"
	"os/exec"
	"os/user"
	"path/filepath"
	"strings"
)

const (
	serviceName      = "sibillo-device"
	dedicatedUser    = "sibillo-device"
	installedBinary  = "/usr/local/bin/sibillo-device"
	installedUnit    = "/etc/systemd/system/sibillo-device.service"
	installedUsers   = "/etc/sysusers.d/sibillo-device.conf"
	installedTmpfile = "/etc/tmpfiles.d/sibillo-device.conf"
	dropInDir        = "/etc/systemd/system/sibillo-device.service.d"
	dropInFile       = dropInDir + "/account.conf"
	sudoersFile      = "/etc/sudoers.d/sibillo-device"
	sudoersRule      = "sibillo-device ALL=(ALL) NOPASSWD: ALL\n"
	serviceHome      = "/var/lib/sibillo-device"
	serviceShell     = "/usr/sbin/nologin"
	serviceComment   = "Sibillo device service"
	sysusersFile     = "u sibillo-device - \"Sibillo device service\" /var/lib/sibillo-device /usr/sbin/nologin\n" +
		"g sibillo-emit -\nm sibillo-device sibillo-emit\n"
	credentialSource = "/etc/sibillo-device/credential"
)

// unitFile is the systemd unit of the service whose binary is at binary.
func unitFile(binary string) string {
	return `[Unit]
Description=Sibillo device service
Documentation=https://sibillo.org/
After=network-online.target
Wants=network-online.target
ConditionPathExists=` + credentialSource + `

[Service]
Type=simple
ExecStart=` + binary + ` run
User=sibillo-device
NoNewPrivileges=yes
StateDirectory=sibillo-device
StateDirectoryMode=0700
LoadCredential=credential:` + credentialSource + `
Restart=on-failure
RestartSec=5
RestartPreventExitStatus=3 4

[Install]
WantedBy=multi-user.target
`
}

func systemdRuns() bool {
	info, err := os.Stat("/run/systemd/system")
	return err == nil && info.IsDir()
}

func systemctl(arguments ...string) error {
	command := exec.Command("systemctl", arguments...)
	command.Stdout, command.Stderr = os.Stdout, os.Stderr
	return command.Run()
}

// createUser makes the dedicated user, with systemd-sysusers where there is one.
func createUser(sysusers string) error {
	if _, err := user.Lookup(dedicatedUser); err == nil {
		return nil
	}
	if path, err := exec.LookPath("systemd-sysusers"); err == nil {
		command := exec.Command(path, sysusers)
		command.Stdout, command.Stderr = os.Stdout, os.Stderr
		if err := command.Run(); err == nil {
			return nil
		}
	}
	command := exec.Command("useradd", "--system", "--home-dir", serviceHome, "--no-create-home",
		"--shell", serviceShell, "--comment", serviceComment, dedicatedUser)
	command.Stdout, command.Stderr = os.Stdout, os.Stderr
	if err := command.Run(); err != nil {
		return fmt.Errorf("the user %s cannot be created: %w", dedicatedUser, err)
	}
	return nil
}

func install() int {
	if !needRoot("install") {
		return exitFailed
	}
	self, err := os.Executable()
	if err != nil {
		return fail("the binary cannot be found: %v", err)
	}
	if resolved, err := filepath.EvalSymlinks(self); err == nil {
		self = resolved
	}
	if self != installedBinary {
		if err := copyFile(self, installedBinary, 0o755); err != nil {
			return fail("the binary cannot be copied to %s: %v", installedBinary, err)
		}
	}
	if err := writeFileAtomically(installedUnit, []byte(unitFile(installedBinary)), 0o644); err != nil {
		return fail("the unit cannot be written: %v", err)
	}
	if err := writeFileAtomically(installedUsers, []byte(sysusersFile), 0o644); err != nil {
		return fail("the user's file cannot be written: %v", err)
	}
	if err := createUser(installedUsers); err != nil {
		return fail("%v", err)
	}
	if err := writeFileAtomically(installedTmpfile, []byte(tmpfilesFile), 0o644); err != nil {
		return fail("the spool's file cannot be written: %v", err)
	}
	if err := setUpEvents(); err != nil {
		return fail("%v", err)
	}
	if err := os.MkdirAll(configDir(), 0o755); err != nil {
		return fail("%v", err)
	}
	if systemdRuns() {
		_ = systemctl("daemon-reload")
	}
	fmt.Println("Installed. Pair this device with: sudo sibillo-device pair <instance URL>")
	return 0
}

func uninstall(purge bool) int {
	if !needRoot("uninstall") {
		return exitFailed
	}
	if systemdRuns() {
		_ = systemctl("disable", "--now", serviceName)
	}
	for _, path := range []string{installedUnit, installedUsers, installedTmpfile, dropInFile, sudoersFile, installedBinary} {
		if err := os.Remove(path); err != nil && !errors.Is(err, os.ErrNotExist) {
			return fail("%s cannot be removed: %v", path, err)
		}
	}
	_ = os.Remove(dropInDir)
	if purge {
		for _, path := range []string{configDir(), stateDir(), spoolRoot()} {
			if err := os.RemoveAll(path); err != nil {
				return fail("%s cannot be removed: %v", path, err)
			}
		}
	}
	if systemdRuns() {
		_ = systemctl("daemon-reload")
	}
	fmt.Println("Uninstalled.")
	return 0
}

// configure chooses the account the service runs as (DEV-007).
func configure(arguments []string) int {
	if !needRoot("configure") {
		return exitFailed
	}
	account, sudo, err := chosenAccount(arguments)
	if err != nil {
		return fail("%v", err)
	}
	if account != "root" && account != dedicatedUser {
		if _, err := user.Lookup(account); err != nil {
			return fail("there is no user %q on this machine", account)
		}
	}
	if err := joinEmitGroup(account); err != nil {
		return fail("%v", err)
	}
	privileged := sudo || account == "root"
	if account == dedicatedUser && !sudo {
		if err := removeIfThere(dropInFile); err != nil {
			return fail("%v", err)
		}
		_ = os.Remove(dropInDir)
	} else {
		lines := []string{"[Service]", "User=" + account}
		if privileged {
			// sudo needs new privileges; root has them all already.
			lines = append(lines, "NoNewPrivileges=no")
		}
		if err := writeFileAtomically(dropInFile, []byte(strings.Join(lines, "\n")+"\n"), 0o644); err != nil {
			return fail("the account cannot be written: %v", err)
		}
	}
	if sudo {
		if err := writeFileAtomically(sudoersFile, []byte(sudoersRule), 0o440); err != nil {
			return fail("the sudo rule cannot be written: %v", err)
		}
	} else if err := removeIfThere(sudoersFile); err != nil {
		return fail("%v", err)
	}
	if systemdRuns() {
		_ = systemctl("daemon-reload")
		_ = systemctl("try-restart", serviceName)
	}
	fmt.Printf("The service runs as %s.\n", describeAccount(account, sudo))
	return 0
}

func chosenAccount(arguments []string) (string, bool, error) {
	switch {
	case len(arguments) == 1 && arguments[0] == "--dedicated":
		return dedicatedUser, false, nil
	case len(arguments) == 1 && arguments[0] == "--sudo":
		return dedicatedUser, true, nil
	case len(arguments) == 1 && arguments[0] == "--root":
		return "root", false, nil
	case len(arguments) == 2 && arguments[0] == "--as-user" && arguments[1] != "":
		return arguments[1], false, nil
	}
	return "", false, errors.New("configure takes one of --dedicated, --as-user <name>, --sudo or --root")
}

func describeAccount(account string, sudo bool) string {
	if sudo {
		return account + ", with sudo"
	}
	return account
}

// configuredAccount is the account `configure` chose, as `status` shows it.
func configuredAccount() string {
	raw, err := os.ReadFile(dropInFile)
	if err != nil {
		return dedicatedUser
	}
	account := dedicatedUser
	for _, line := range strings.Split(string(raw), "\n") {
		if value, ok := strings.CutPrefix(strings.TrimSpace(line), "User="); ok {
			account = value
		}
	}
	if _, err := os.Stat(sudoersFile); err == nil {
		return describeAccount(account, true)
	}
	return account
}

func removeIfThere(path string) error {
	if err := os.Remove(path); err != nil && !errors.Is(err, os.ErrNotExist) {
		return fmt.Errorf("%s cannot be removed: %w", path, err)
	}
	return nil
}

func copyFile(source, destination string, mode os.FileMode) error {
	in, err := os.Open(source)
	if err != nil {
		return err
	}
	defer in.Close()
	data, err := io.ReadAll(in)
	if err != nil {
		return err
	}
	return writeFileAtomically(destination, data, mode)
}
