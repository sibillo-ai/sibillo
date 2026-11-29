package main

// The device service's tools (DEV-003, device-protocol.md). Every result is one
// text block of at most resultBytes bytes: a longer text is cut to its
// beginning and end, and kept whole in the state directory for 24 hours.

import (
	"bufio"
	"bytes"
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"strings"
	"syscall"
	"time"
	"unicode/utf8"
)

const (
	resultBytes     = 10_000
	headBytes       = 6_000
	tailBytes       = 3_000
	keptFor         = 24 * time.Hour
	defaultTimeout  = 120
	maxTimeout      = 600
	defaultLines    = 2000
	maxEntries      = 1000
	maxMatches      = 1000
	maxWriteBytes   = 1 << 20
	maxSearchBytes  = 10 << 20
	maxOutputBytes  = 256 << 20
	binarySniffSize = 8000
)

// toolResult is the result of tools/call.
type toolResult struct {
	Content           []textBlock    `json:"content"`
	StructuredContent map[string]any `json:"structuredContent,omitempty"`
	IsError           bool           `json:"isError,omitempty"`
}

type textBlock struct {
	Type string `json:"type"`
	Text string `json:"text"`
}

func textResult(text string) toolResult {
	return toolResult{Content: []textBlock{{Type: "text", Text: text}}}
}

func errorResult(format string, values ...any) toolResult {
	result := textResult(fmt.Sprintf(format, values...))
	result.IsError = true
	return result
}

type tool struct {
	name        string
	description string
	schema      map[string]any
	run         func(ctx context.Context, arguments json.RawMessage) toolResult
}

func object(properties map[string]any, required ...string) map[string]any {
	schema := map[string]any{"type": "object", "properties": properties}
	if len(required) > 0 {
		schema["required"] = required
	}
	return schema
}

var str = map[string]any{"type": "string"}
var integer = map[string]any{"type": "integer"}
var boolean = map[string]any{"type": "boolean"}

// tools are what the device lists; the instance offers its own definitions of them (DEV-004).
var tools = []tool{
	{"run_command", "Run a command with bash -c.", object(map[string]any{"command": str, "cwd": str, "timeout_s": integer}, "command"), runCommand},
	{"read_file", "Read lines of a file.", object(map[string]any{"path": str, "offset": integer, "limit": integer}, "path"), readFile},
	{"write_file", "Write a file.", object(map[string]any{"path": str, "content": str}, "path", "content"), writeFile},
	{"edit_file", "Replace text in a file.", object(map[string]any{"path": str, "old_text": str, "new_text": str, "replace_all": boolean}, "path", "old_text", "new_text"), editFile},
	{"list_directory", "List a directory.", object(map[string]any{"path": str}), listDirectory},
	{"find_files", "Find files by a glob.", object(map[string]any{"pattern": str, "path": str}, "pattern"), findFiles},
	{"search_text", "Search the text of files.", object(map[string]any{"pattern": str, "path": str, "glob": str, "ignore_case": boolean}, "pattern"), searchText},
}

func findTool(name string) *tool {
	for index := range tools {
		if tools[index].name == name {
			return &tools[index]
		}
	}
	return nil
}

// decode reads a call's arguments, refusing unknown ones.
func decode(arguments json.RawMessage, into any) error {
	if len(arguments) == 0 || string(arguments) == "null" {
		arguments = []byte("{}")
	}
	decoder := json.NewDecoder(bytes.NewReader(arguments))
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(into); err != nil {
		return fmt.Errorf("the arguments are not valid: %w", err)
	}
	return nil
}

// home is the home directory of the service's account.
func home() string {
	if dir, err := os.UserHomeDir(); err == nil && dir != "" {
		return dir
	}
	return "/"
}

// resolve makes a path absolute, from the home directory of the service's account.
func resolve(path string) string {
	if path == "" {
		return home()
	}
	if filepath.IsAbs(path) {
		return filepath.Clean(path)
	}
	return filepath.Join(home(), path)
}

// bounded cuts a text to the bound, keeping it whole on the device when it is longer.
func bounded(text string, reserve int) string {
	if len(text)+reserve <= resultBytes {
		return text
	}
	path, err := keep([]byte(text))
	return cut(text, len(text), path, err)
}

func cut(text string, total int, path string, kept error) string {
	head := text[:min(headBytes, len(text))]
	tail := ""
	if len(text) > headBytes {
		tail = text[max(headBytes, len(text)-tailBytes):]
	}
	return pieces(head, tail, int64(total), path, kept)
}

// pieces joins the beginning and the end of a long output with a line that says where the whole is kept.
func pieces(head, tail string, total int64, path string, kept error) string {
	omitted := total - int64(len(head)) - int64(len(tail))
	where := fmt.Sprintf("the whole output is kept on this device for 24 hours at %s: read the rest with device_read_file", path)
	if kept != nil {
		where = "the whole output could not be kept on this device"
	}
	head, tail = strings.ToValidUTF8(head, ""), strings.ToValidUTF8(tail, "")
	return fmt.Sprintf("%s\n[%d bytes of %d omitted; %s]\n%s", strings.TrimSuffix(head, "\n"), omitted, total, where, tail)
}

func outputsDir() string {
	return filepath.Join(stateDir(), "outputs")
}

// newOutput creates a file for a whole output, readable by the service's account alone.
func newOutput() (*os.File, error) {
	if err := os.MkdirAll(outputsDir(), 0o700); err != nil {
		return nil, err
	}
	name := make([]byte, 8)
	if _, err := rand.Read(name); err != nil {
		return nil, err
	}
	path := filepath.Join(outputsDir(), time.Now().UTC().Format("20060102-150405")+"-"+hex.EncodeToString(name)+".txt")
	return os.OpenFile(path, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0o600)
}

func keep(data []byte) (string, error) {
	file, err := newOutput()
	if err != nil {
		return "", err
	}
	defer file.Close()
	if _, err := file.Write(data); err != nil {
		return "", err
	}
	return file.Name(), nil
}

// forgetOutputs removes the whole outputs older than 24 hours.
func forgetOutputs() {
	entries, err := os.ReadDir(outputsDir())
	if err != nil {
		return
	}
	for _, entry := range entries {
		info, err := entry.Info()
		if err == nil && time.Since(info.ModTime()) > keptFor {
			_ = os.Remove(filepath.Join(outputsDir(), entry.Name()))
		}
	}
}

// run_command.

type commandArguments struct {
	Command  *string `json:"command"`
	Cwd      *string `json:"cwd"`
	TimeoutS *int    `json:"timeout_s"`
}

func runCommand(ctx context.Context, raw json.RawMessage) toolResult {
	var arguments commandArguments
	if err := decode(raw, &arguments); err != nil {
		return errorResult("%v", err)
	}
	if arguments.Command == nil || strings.TrimSpace(*arguments.Command) == "" {
		return errorResult("command is required")
	}
	timeout := defaultTimeout
	if arguments.TimeoutS != nil {
		timeout = *arguments.TimeoutS
	}
	if timeout < 1 || timeout > maxTimeout {
		return errorResult("timeout_s must be from 1 to %d seconds", maxTimeout)
	}
	dir := home()
	if arguments.Cwd != nil {
		dir = resolve(*arguments.Cwd)
	}
	if info, err := os.Stat(dir); err != nil || !info.IsDir() {
		return errorResult("the working directory %s does not exist", dir)
	}
	output, err := newOutput()
	if err != nil {
		return errorResult("the command's output could not be kept: %v", err)
	}
	keepOutput := false
	defer func() {
		output.Close()
		if !keepOutput {
			_ = os.Remove(output.Name())
		}
	}()
	command := exec.Command("bash", "-c", *arguments.Command)
	command.Dir = dir
	command.Stdin = nil
	limited := &limitedWriter{file: output, left: maxOutputBytes}
	command.Stdout = limited
	command.Stderr = limited
	command.SysProcAttr = &syscall.SysProcAttr{Setpgid: true}
	if err := command.Start(); err != nil {
		return errorResult("the command could not start: %v", err)
	}
	done := make(chan error, 1)
	go func() { done <- command.Wait() }()
	timedOut := false
	select {
	case <-done:
	case <-time.After(time.Duration(timeout) * time.Second):
		timedOut = true
		_ = syscall.Kill(-command.Process.Pid, syscall.SIGKILL)
		<-done
	case <-ctx.Done():
		_ = syscall.Kill(-command.Process.Pid, syscall.SIGKILL)
		<-done
		return errorResult("the device connection closed before the command ended")
	}
	reap(command.Process.Pid)
	exitCode := command.ProcessState.ExitCode()
	if waited, ok := command.ProcessState.Sys().(syscall.WaitStatus); ok && waited.Signaled() {
		exitCode = 128 + int(waited.Signal())
	}
	// The exit code and the timeout are in structuredContent; the text is the output alone.
	total := limited.written
	var text string
	if total <= resultBytes {
		data, _ := os.ReadFile(output.Name())
		text = strings.ToValidUTF8(string(data), "\uFFFD")
	} else {
		keepOutput = true
		text = keptPieces(output.Name(), total)
	}
	if limited.dropped > 0 {
		text += fmt.Sprintf("\n[%d more bytes of output were dropped]", limited.dropped)
	}
	result := textResult(text)
	result.StructuredContent = map[string]any{"exit_code": exitCode, "timed_out": timedOut}
	return result
}

// keptPieces reads the beginning and the end of a whole output kept in a file.
func keptPieces(path string, total int64) string {
	file, err := os.Open(path)
	if err != nil {
		return pieces("", "", total, path, err)
	}
	defer file.Close()
	head := make([]byte, headBytes)
	read, _ := file.ReadAt(head, 0)
	tail := make([]byte, tailBytes)
	count, _ := file.ReadAt(tail, max(int64(headBytes), total-tailBytes))
	return pieces(string(head[:read]), string(tail[:count]), total, path, nil)
}

// limitedWriter keeps at most left bytes of a command's output in its file.
type limitedWriter struct {
	file    *os.File
	left    int64
	written int64
	dropped int64
}

func (w *limitedWriter) Write(data []byte) (int, error) {
	keep := min(int64(len(data)), w.left)
	if keep > 0 {
		n, err := w.file.Write(data[:keep])
		w.written += int64(n)
		w.left -= int64(n)
		if err != nil {
			return len(data), nil
		}
	}
	w.dropped += int64(len(data)) - keep
	return len(data), nil
}

// read_file.

type readArguments struct {
	Path   *string `json:"path"`
	Offset *int    `json:"offset"`
	Limit  *int    `json:"limit"`
}

func readFile(_ context.Context, raw json.RawMessage) toolResult {
	var arguments readArguments
	if err := decode(raw, &arguments); err != nil {
		return errorResult("%v", err)
	}
	if arguments.Path == nil || *arguments.Path == "" {
		return errorResult("path is required")
	}
	offset, limit := 1, defaultLines
	if arguments.Offset != nil {
		offset = *arguments.Offset
	}
	if arguments.Limit != nil {
		limit = *arguments.Limit
	}
	if offset < 1 || limit < 1 {
		return errorResult("offset and limit start from 1")
	}
	path := resolve(*arguments.Path)
	file, err := os.Open(path)
	if err != nil {
		return errorResult("%s cannot be read: %v", path, plain(err))
	}
	defer file.Close()
	if info, err := file.Stat(); err == nil && info.IsDir() {
		return errorResult("%s is a directory: list it with device_list_directory", path)
	}
	reader := bufio.NewReader(file)
	var out strings.Builder
	number := 0
	for shown := 0; shown < limit; {
		line, err := reader.ReadString('\n')
		if line != "" {
			number++
			if number >= offset {
				fmt.Fprintf(&out, "%d\t%s\n", number, strings.ToValidUTF8(strings.TrimRight(line, "\r\n"), "\uFFFD"))
				shown++
			}
		}
		if err != nil {
			if !errors.Is(err, io.EOF) {
				return errorResult("%s cannot be read: %v", path, err)
			}
			break
		}
	}
	return textResult(bounded(strings.TrimSuffix(out.String(), "\n"), 0))
}

// write_file.

type writeArguments struct {
	Path    *string `json:"path"`
	Content *string `json:"content"`
}

func writeFile(_ context.Context, raw json.RawMessage) toolResult {
	var arguments writeArguments
	if err := decode(raw, &arguments); err != nil {
		return errorResult("%v", err)
	}
	if arguments.Path == nil || *arguments.Path == "" || arguments.Content == nil {
		return errorResult("path and content are required")
	}
	if len(*arguments.Content) > maxWriteBytes {
		return errorResult("content is larger than %d bytes", maxWriteBytes)
	}
	path := resolve(*arguments.Path)
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		return errorResult("the directory of %s cannot be made: %v", path, plain(err))
	}
	mode := os.FileMode(0o644)
	if info, err := os.Stat(path); err == nil {
		mode = info.Mode().Perm()
	}
	if err := os.WriteFile(path, []byte(*arguments.Content), mode); err != nil {
		return errorResult("%s cannot be written: %v", path, plain(err))
	}
	return textResult(fmt.Sprintf("Wrote %d bytes to %s", len(*arguments.Content), path))
}

// edit_file.

type editArguments struct {
	Path       *string `json:"path"`
	OldText    *string `json:"old_text"`
	NewText    *string `json:"new_text"`
	ReplaceAll *bool   `json:"replace_all"`
}

func editFile(_ context.Context, raw json.RawMessage) toolResult {
	var arguments editArguments
	if err := decode(raw, &arguments); err != nil {
		return errorResult("%v", err)
	}
	if arguments.Path == nil || arguments.OldText == nil || arguments.NewText == nil || *arguments.OldText == "" {
		return errorResult("path, old_text and new_text are required, and old_text is not empty")
	}
	path := resolve(*arguments.Path)
	info, err := os.Stat(path)
	if err != nil {
		return errorResult("%s cannot be read: %v", path, plain(err))
	}
	data, err := os.ReadFile(path)
	if err != nil {
		return errorResult("%s cannot be read: %v", path, plain(err))
	}
	content := string(data)
	count := strings.Count(content, *arguments.OldText)
	every := arguments.ReplaceAll != nil && *arguments.ReplaceAll
	switch {
	case count == 0:
		return errorResult("old_text does not occur in %s", path)
	case count > 1 && !every:
		return errorResult("old_text occurs %d times in %s: give more of the text around it, or replace_all", count, path)
	}
	replaced := strings.ReplaceAll(content, *arguments.OldText, *arguments.NewText)
	if err := os.WriteFile(path, []byte(replaced), info.Mode().Perm()); err != nil {
		return errorResult("%s cannot be written: %v", path, plain(err))
	}
	return textResult(fmt.Sprintf("Replaced %d occurrence(s) in %s", count, path))
}

// list_directory.

type pathArguments struct {
	Path *string `json:"path"`
}

func listDirectory(_ context.Context, raw json.RawMessage) toolResult {
	var arguments pathArguments
	if err := decode(raw, &arguments); err != nil {
		return errorResult("%v", err)
	}
	path := home()
	if arguments.Path != nil {
		path = resolve(*arguments.Path)
	}
	entries, err := os.ReadDir(path)
	if err != nil {
		return errorResult("%s cannot be listed: %v", path, plain(err))
	}
	var out strings.Builder
	for index, entry := range entries {
		if index == maxEntries {
			fmt.Fprintf(&out, "[%d more entries not listed]\n", len(entries)-maxEntries)
			break
		}
		kind := "file"
		var size int64
		changed := ""
		if info, err := entry.Info(); err == nil {
			size = info.Size()
			changed = info.ModTime().UTC().Format(time.RFC3339)
			switch {
			case info.Mode()&fs.ModeSymlink != 0:
				kind = "link"
			case info.IsDir():
				kind = "dir"
			case !info.Mode().IsRegular():
				kind = "other"
			}
		}
		fmt.Fprintf(&out, "%s %d %s %s\n", kind, size, changed, entry.Name())
	}
	if out.Len() == 0 {
		return textResult(fmt.Sprintf("%s is empty", path))
	}
	return textResult(bounded(strings.TrimSuffix(out.String(), "\n"), 0))
}

// find_files.

type findArguments struct {
	Pattern *string `json:"pattern"`
	Path    *string `json:"path"`
}

// skipped are directories of the kernel, never searched from the root.
var skipped = map[string]bool{"/proc": true, "/sys": true, "/dev": true, "/run": true}

func findFiles(ctx context.Context, raw json.RawMessage) toolResult {
	var arguments findArguments
	if err := decode(raw, &arguments); err != nil {
		return errorResult("%v", err)
	}
	if arguments.Pattern == nil || *arguments.Pattern == "" {
		return errorResult("pattern is required")
	}
	root := home()
	if arguments.Path != nil {
		root = resolve(*arguments.Path)
	}
	pattern := *arguments.Pattern
	if filepath.IsAbs(pattern) {
		root, pattern = "/", strings.TrimPrefix(pattern, "/")
	}
	parts := strings.Split(filepath.ToSlash(pattern), "/")
	for _, part := range parts {
		if _, err := filepath.Match(part, ""); err != nil {
			return errorResult("the pattern is not a valid glob: %v", err)
		}
	}
	var found []string
	more := false
	err := filepath.WalkDir(root, func(path string, entry fs.DirEntry, err error) error {
		if ctx.Err() != nil {
			return ctx.Err()
		}
		if err != nil {
			if entry != nil && entry.IsDir() {
				return fs.SkipDir
			}
			return nil
		}
		if path == root {
			return nil
		}
		if entry.IsDir() && skipped[path] {
			return fs.SkipDir
		}
		relative, err := filepath.Rel(root, path)
		if err != nil {
			return nil
		}
		if matchGlob(parts, strings.Split(filepath.ToSlash(relative), "/")) {
			if len(found) == maxMatches {
				more = true
				return fs.SkipAll
			}
			found = append(found, path)
		}
		return nil
	})
	if err != nil && !errors.Is(err, fs.SkipAll) {
		return errorResult("%s cannot be searched: %v", root, plain(err))
	}
	if len(found) == 0 {
		return textResult("No file matches.")
	}
	text := strings.Join(found, "\n")
	if more {
		text += fmt.Sprintf("\n[more than %d matches: narrow the pattern]", maxMatches)
	}
	return textResult(bounded(text, 0))
}

// matchGlob matches path segments against glob segments, where ** matches any number of them.
func matchGlob(pattern, path []string) bool {
	if len(pattern) == 0 {
		return len(path) == 0
	}
	if pattern[0] == "**" {
		if matchGlob(pattern[1:], path) {
			return true
		}
		return len(path) > 0 && matchGlob(pattern, path[1:])
	}
	if len(path) == 0 {
		return false
	}
	matched, err := filepath.Match(pattern[0], path[0])
	return err == nil && matched && matchGlob(pattern[1:], path[1:])
}

// search_text.

type searchArguments struct {
	Pattern    *string `json:"pattern"`
	Path       *string `json:"path"`
	Glob       *string `json:"glob"`
	IgnoreCase *bool   `json:"ignore_case"`
}

func searchText(ctx context.Context, raw json.RawMessage) toolResult {
	var arguments searchArguments
	if err := decode(raw, &arguments); err != nil {
		return errorResult("%v", err)
	}
	if arguments.Pattern == nil || *arguments.Pattern == "" {
		return errorResult("pattern is required")
	}
	expression := *arguments.Pattern
	if arguments.IgnoreCase != nil && *arguments.IgnoreCase {
		expression = "(?i)" + expression
	}
	compiled, err := regexp.Compile(expression)
	if err != nil {
		return errorResult("the pattern is not a valid regular expression: %v", err)
	}
	glob := ""
	if arguments.Glob != nil {
		glob = *arguments.Glob
		if _, err := filepath.Match(glob, ""); err != nil {
			return errorResult("the glob is not valid: %v", err)
		}
	}
	root := home()
	if arguments.Path != nil {
		root = resolve(*arguments.Path)
	}
	var matches []string
	more := false
	walked := filepath.WalkDir(root, func(path string, entry fs.DirEntry, err error) error {
		if ctx.Err() != nil {
			return ctx.Err()
		}
		if err != nil {
			if entry != nil && entry.IsDir() {
				return fs.SkipDir
			}
			return nil
		}
		if entry.IsDir() {
			if skipped[path] || (path != root && entry.Name() == ".git") {
				return fs.SkipDir
			}
			return nil
		}
		if !entry.Type().IsRegular() {
			return nil
		}
		if glob != "" {
			if matched, _ := filepath.Match(glob, entry.Name()); !matched {
				return nil
			}
		}
		found, full := searchFile(path, compiled, maxMatches-len(matches))
		matches = append(matches, found...)
		if full {
			more = true
			return fs.SkipAll
		}
		return nil
	})
	if walked != nil && !errors.Is(walked, fs.SkipAll) {
		return errorResult("%s cannot be searched: %v", root, plain(walked))
	}
	if len(matches) == 0 {
		return textResult("No match.")
	}
	text := strings.Join(matches, "\n")
	if more {
		text += fmt.Sprintf("\n[more than %d matches: narrow the search]", maxMatches)
	}
	return textResult(bounded(text, 0))
}

// searchFile gives the matching lines of a text file, at most left of them, and whether there were more.
func searchFile(path string, compiled *regexp.Regexp, left int) ([]string, bool) {
	info, err := os.Stat(path)
	if err != nil || info.Size() > maxSearchBytes {
		return nil, false
	}
	data, err := os.ReadFile(path)
	if err != nil || bytes.IndexByte(data[:min(len(data), binarySniffSize)], 0) >= 0 {
		return nil, false
	}
	var found []string
	for number, line := range strings.Split(string(data), "\n") {
		line = strings.TrimRight(line, "\r")
		if !compiled.MatchString(line) {
			continue
		}
		if len(found) == left {
			return found, true
		}
		if !utf8.ValidString(line) {
			line = strings.ToValidUTF8(line, "\uFFFD")
		}
		found = append(found, fmt.Sprintf("%s:%d:%s", path, number+1, line))
	}
	return found, false
}

// plain is an error of the file system without the path, which the message already names.
func plain(err error) error {
	var pathError *fs.PathError
	if errors.As(err, &pathError) {
		return pathError.Err
	}
	return err
}
