// Command sibillo-device is the device service for Linux (ADR-0148, specs/contracts/device-service.md).
//
// It pairs the machine to one user of a Sibillo instance with a code the user
// confirms, keeps the device connection open (specs/contracts/device-protocol.md)
// and runs the tools the instance asks for, each approved by the user first. It
// uses Go's standard library only.
package main

import (
	"fmt"
	"os"
)

// Version is the release version of the device service.
const Version = "0.2.0"

// The device protocol versions this program supports (DEV-014).
const (
	ProtocolMin = 1
	ProtocolMax = 1
)

// Exit codes of `run` (device-service.md).
const (
	exitFailed   = 1
	exitProtocol = 2
	exitUnpaired = 3
	exitRevoked  = 4
)

const usage = `Usage:
  sibillo-device version
  sibillo-device pair <instance URL>
  sibillo-device run
  sibillo-device status
  sibillo-device emit <description> [--data <text> | --data -]
  sibillo-device configure --dedicated | --as-user <name> | --sudo | --root
  sibillo-device install
  sibillo-device uninstall [--purge]
`

func main() {
	os.Exit(dispatch(os.Args[1:]))
}

func dispatch(arguments []string) int {
	if len(arguments) == 0 {
		fmt.Fprint(os.Stderr, usage)
		return exitFailed
	}
	command, rest := arguments[0], arguments[1:]
	switch command {
	case "version", "--version":
		fmt.Printf("sibillo-device %s (device protocol %d-%d)\n", Version, ProtocolMin, ProtocolMax)
		return 0
	case "pair":
		if len(rest) != 1 {
			return fail("pair needs the URL of the instance, such as https://sibillo.example")
		}
		return pair(rest[0])
	case "run":
		return run()
	case "status":
		return status()
	case "emit":
		return emit(rest)
	case "setup-events":
		// What the packages run as they are installed: the group sibillo-emit and the spool (DEV-010).
		return setUpEventsCommand()
	case "tmpfiles":
		fmt.Print(tmpfilesFile)
		return 0
	case "configure":
		return configure(rest)
	case "install":
		return install()
	case "uninstall":
		purge := len(rest) == 1 && rest[0] == "--purge"
		if len(rest) > 1 || (len(rest) == 1 && !purge) {
			return fail("uninstall takes only --purge")
		}
		return uninstall(purge)
	case "unit":
		// What the packages install, written by the same code as `install` (device-service.md).
		if len(rest) != 1 {
			return fail("unit needs the path of the binary")
		}
		fmt.Print(unitFile(rest[0]))
		return 0
	case "sysusers":
		fmt.Print(sysusersFile)
		return 0
	case "help", "--help", "-h":
		fmt.Print(usage)
		return 0
	}
	fmt.Fprint(os.Stderr, usage)
	return exitFailed
}

// fail writes why a command failed and gives its exit code.
func fail(format string, values ...any) int {
	fmt.Fprintf(os.Stderr, "sibillo-device: "+format+"\n", values...)
	return exitFailed
}

// needRoot refuses a command that changes the system when it does not run as root.
func needRoot(command string) bool {
	if os.Geteuid() != 0 {
		fmt.Fprintf(os.Stderr, "sibillo-device: %s needs root: run it with sudo\n", command)
		return false
	}
	return true
}
