package main

// Device events (DEV-010, ADR-0150, device-service.md, device-protocol.md):
// `emit`, which any script of the machine runs to queue an event in the spool,
// the group that may do so, and the delivery of the spool's events over the
// device connection with the MCP Events extension.

import (
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math/rand/v2"
	"os"
	"os/exec"
	"os/user"
	"path/filepath"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"
)

const (
	eventsExtension   = "io.modelcontextprotocol/events"
	eventType         = "device_event"
	emitGroup         = "sibillo-emit"
	defaultSpoolRoot  = "/var/spool/sibillo-device"
	spoolEvents       = "events"
	droppedFile       = "dropped"
	queueLimit        = 1000
	descriptionLimit  = 200
	dataLimit         = 64 * 1024
	dataHead          = 48 * 1024
	dataTail          = 15 * 1024
	defaultMaxEvents  = 20
	largestMaxEvents  = 100
	exitNotAllowed    = 5
	exitBadDescriptor = 6
	spoolCheckEvery   = time.Second
	tmpfilesFile      = "d /var/spool/sibillo-device 2770 root sibillo-emit -\nd /var/spool/sibillo-device/events 2770 root sibillo-emit -\n"
)

// eventName is the name of an event's file in the spool, without `.json`: its ID.
var eventName = regexp.MustCompile(`^[0-9]{20}-[0-9a-f]{8}$`)

// queuedEvent is an event as the spool holds it.
type queuedEvent struct {
	Description string `json:"description"`
	Data        string `json:"data"`
	Account     string `json:"account"`
	EmittedAt   string `json:"emitted_at"`
}

func spoolRoot() string {
	if dir := os.Getenv("SIBILLO_DEVICE_SPOOL_DIR"); dir != "" {
		return dir
	}
	return defaultSpoolRoot
}

func spoolDir() string {
	return filepath.Join(spoolRoot(), spoolEvents)
}

// emit queues an event (`sibillo-device emit <description> [--data <text>]`).
func emit(arguments []string) int {
	var description, data string
	var haveDescription, haveData bool
	for index := 0; index < len(arguments); index++ {
		switch argument := arguments[index]; {
		case argument == "--data":
			if index+1 >= len(arguments) || haveData {
				return fail("emit: --data needs its text, or - to read it from stdin")
			}
			index++
			data, haveData = arguments[index], true
		case !haveDescription:
			description, haveDescription = argument, true
		default:
			return fail("emit takes one description: quote it, as in sibillo-device emit 'Backup failed'")
		}
	}
	if problem := checkDescription(description); problem != "" {
		fmt.Fprintln(os.Stderr, "sibillo-device: "+problem)
		return exitBadDescriptor
	}
	if haveData && data == "-" {
		read, err := io.ReadAll(os.Stdin)
		if err != nil {
			return fail("emit: stdin cannot be read: %v", err)
		}
		data = string(read)
	}
	event := queuedEvent{
		Description: description,
		Data:        cutData(strings.ToValidUTF8(data, "�")),
		Account:     accountName(),
		EmittedAt:   time.Now().UTC().Format(time.RFC3339Nano),
	}
	if err := queue(event); err != nil {
		if errors.Is(err, os.ErrPermission) {
			fmt.Fprintf(os.Stderr,
				"sibillo-device: only root and the members of the group %s may emit device events\n", emitGroup)
			return exitNotAllowed
		}
		return fail("emit: %v", err)
	}
	return 0
}

// checkDescription says what is wrong with a description, or nothing.
func checkDescription(description string) string {
	switch {
	case strings.TrimSpace(description) == "":
		return "emit needs a description of what happened, such as 'Nightly backup failed'"
	case strings.ContainsAny(description, "\r\n"):
		return "a description is one line"
	case utf8.RuneCountInString(description) > descriptionLimit:
		return fmt.Sprintf("a description has at most %d characters", descriptionLimit)
	case !utf8.ValidString(description):
		return "a description must be UTF-8 text"
	}
	return ""
}

// cutData keeps data of at most dataLimit bytes: a longer one is cut to its beginning and end.
func cutData(data string) string {
	if len(data) <= dataLimit {
		return data
	}
	head := dataHead
	for head > 0 && !utf8.RuneStart(data[head]) {
		head--
	}
	tail := len(data) - dataTail
	for tail < len(data) && !utf8.RuneStart(data[tail]) {
		tail++
	}
	return data[:head] + fmt.Sprintf("\n[… %d bytes cut …]\n", tail-head) + data[tail:]
}

// newEventID is the time of emission in nanoseconds and a random part, so that names sort in their order.
func newEventID() string {
	return fmt.Sprintf("%020d-%08x", time.Now().UnixNano(), rand.Uint32())
}

// queue writes the event into the spool, whole and then renamed, and keeps the spool within its limit.
func queue(event queuedEvent) error {
	dir := spoolDir()
	if _, err := os.Stat(dir); errors.Is(err, os.ErrNotExist) && os.Geteuid() == 0 {
		if err := makeSpool(); err != nil {
			return err
		}
	}
	data, err := json.Marshal(event)
	if err != nil {
		return err
	}
	id := newEventID()
	temporary := filepath.Join(dir, ".emit-"+id)
	file, err := os.OpenFile(temporary, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0o660)
	if err != nil {
		return err
	}
	defer os.Remove(temporary)
	// Whatever the umask, the service's account, a member of the group, reads it and removes it.
	if err := file.Chmod(0o660); err != nil {
		file.Close()
		return err
	}
	if _, err := file.Write(append(data, '\n')); err != nil {
		file.Close()
		return err
	}
	if err := file.Close(); err != nil {
		return err
	}
	if err := os.Rename(temporary, filepath.Join(dir, id+".json")); err != nil {
		return err
	}
	return keepWithinLimit(dir)
}

// keepWithinLimit drops the oldest events past queueLimit, and counts them.
func keepWithinLimit(dir string) error {
	ids, err := queuedIDs(dir)
	if err != nil {
		return err
	}
	dropped := 0
	for len(ids) > queueLimit {
		if err := os.Remove(filepath.Join(dir, ids[0]+".json")); err == nil {
			dropped++
		} else if !errors.Is(err, os.ErrNotExist) {
			return err
		}
		ids = ids[1:]
	}
	if dropped == 0 {
		return nil
	}
	return addDropped(dropped)
}

func addDropped(count int) error {
	path := filepath.Join(spoolRoot(), droppedFile)
	total := droppedCount() + count
	temporary := fmt.Sprintf("%s.%d-%08x", path, os.Getpid(), rand.Uint32())
	if err := os.WriteFile(temporary, []byte(strconv.Itoa(total)+"\n"), 0o660); err != nil {
		return err
	}
	_ = os.Chmod(temporary, 0o660)
	return os.Rename(temporary, path)
}

// droppedCount is the number of events dropped because the spool was full.
func droppedCount() int {
	raw, err := os.ReadFile(filepath.Join(spoolRoot(), droppedFile))
	if err != nil {
		return 0
	}
	count, err := strconv.Atoi(strings.TrimSpace(string(raw)))
	if err != nil || count < 0 {
		return 0
	}
	return count
}

// queuedIDs are the IDs of the events in the spool, oldest first.
func queuedIDs(dir string) ([]string, error) {
	entries, err := os.ReadDir(dir)
	if err != nil {
		return nil, err
	}
	ids := make([]string, 0, len(entries))
	for _, entry := range entries {
		if id, ok := strings.CutSuffix(entry.Name(), ".json"); ok && eventName.MatchString(id) {
			ids = append(ids, id)
		}
	}
	sort.Strings(ids)
	return ids, nil
}

// spoolFacts are the counts the device status reports, when there is a spool.
func spoolFacts() (queued int, dropped int, ok bool) {
	ids, err := queuedIDs(spoolDir())
	if err != nil {
		return 0, 0, false
	}
	return len(ids), droppedCount(), true
}

// pollAnswer answers `events/poll`: the events after the cursor, which acknowledges those up to it.
func pollAnswer(params json.RawMessage) (map[string]any, *rpcError) {
	var asked struct {
		Name      string  `json:"name"`
		Cursor    *string `json:"cursor"`
		MaxEvents int     `json:"maxEvents"`
	}
	if err := json.Unmarshal(params, &asked); err != nil || asked.Name != eventType {
		return nil, &rpcError{Code: -32602, Message: "this device has one event type, " + eventType}
	}
	limit := asked.MaxEvents
	if limit <= 0 {
		limit = defaultMaxEvents
	}
	limit = min(limit, largestMaxEvents)
	dir := spoolDir()
	ids, err := queuedIDs(dir)
	if err != nil {
		ids = nil
	}
	// A cursor this device does not know acknowledges nothing, and the answer holds every queued event.
	known := asked.Cursor != nil && eventName.MatchString(*asked.Cursor)
	if known {
		kept := ids[:0:0]
		for _, id := range ids {
			if id <= *asked.Cursor {
				_ = os.Remove(filepath.Join(dir, id+".json"))
			} else {
				kept = append(kept, id)
			}
		}
		ids = kept
	}
	events := make([]map[string]any, 0, limit)
	var last any
	if asked.Cursor != nil {
		last = *asked.Cursor
	}
	for _, id := range ids {
		if len(events) == limit {
			break
		}
		raw, err := os.ReadFile(filepath.Join(dir, id+".json"))
		if err != nil {
			continue
		}
		var event queuedEvent
		if json.Unmarshal(raw, &event) != nil {
			continue
		}
		events = append(events, map[string]any{
			"eventId":   id,
			"name":      eventType,
			"timestamp": event.EmittedAt,
			"data": map[string]any{
				"description": event.Description,
				"data":        event.Data,
				"account":     event.Account,
			},
		})
		last = id
	}
	return map[string]any{"events": events, "cursor": last}, nil
}

// newestQueued is the ID of the newest event in the spool, or nothing.
func newestQueued() string {
	ids, err := queuedIDs(spoolDir())
	if err != nil || len(ids) == 0 {
		return ""
	}
	return ids[len(ids)-1]
}

// makeSpool makes the spool and its events: owned by root and the group sibillo-emit, which may write to
// them, the count of dropped events in the first and the events in the second.
func makeSpool() error {
	gid := 0
	if group, err := user.LookupGroup(emitGroup); err == nil {
		if parsed, err := strconv.Atoi(group.Gid); err == nil {
			gid = parsed
		}
	}
	for _, dir := range []string{spoolRoot(), spoolDir()} {
		if err := os.MkdirAll(dir, 0o770); err != nil {
			return err
		}
		if err := os.Chown(dir, 0, gid); err != nil {
			return err
		}
		if err := os.Chmod(dir, 0o770|os.ModeSetgid); err != nil {
			return err
		}
	}
	return nil
}

// setUpEvents makes the group sibillo-emit with the service's user in it, and the spool.
func setUpEvents() error {
	if _, err := user.LookupGroup(emitGroup); err != nil {
		command := exec.Command("groupadd", "--system", emitGroup)
		command.Stdout, command.Stderr = os.Stdout, os.Stderr
		if err := command.Run(); err != nil {
			return fmt.Errorf("the group %s cannot be created: %w", emitGroup, err)
		}
	}
	if err := joinEmitGroup(dedicatedUser); err != nil {
		return err
	}
	return makeSpool()
}

// joinEmitGroup adds an account to sibillo-emit, so that the service may read and remove the events.
func joinEmitGroup(account string) error {
	if account == "root" {
		return nil
	}
	found, err := user.Lookup(account)
	if err != nil {
		return fmt.Errorf("there is no user %q on this machine", account)
	}
	group, err := user.LookupGroup(emitGroup)
	if err != nil {
		if err := setUpEvents(); err != nil {
			return err
		}
		if group, err = user.LookupGroup(emitGroup); err != nil {
			return fmt.Errorf("the group %s cannot be found: %w", emitGroup, err)
		}
	}
	if groups, err := found.GroupIds(); err == nil {
		for _, gid := range groups {
			if gid == group.Gid {
				return nil
			}
		}
	}
	command := exec.Command("usermod", "--append", "--groups", emitGroup, account)
	command.Stdout, command.Stderr = os.Stdout, os.Stderr
	if err := command.Run(); err != nil {
		return fmt.Errorf("%s cannot be added to the group %s: %w", account, emitGroup, err)
	}
	return nil
}

// setUpEventsCommand is `sibillo-device setup-events`, which the packages run as they are installed.
func setUpEventsCommand() int {
	if !needRoot("setup-events") {
		return exitFailed
	}
	if err := setUpEvents(); err != nil {
		return fail("%v", err)
	}
	return 0
}
