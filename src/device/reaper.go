package main

// The service reaps what its commands leave behind (DEV-003). A command runs in a
// process group of its own; its children that outlive it are given to the
// service, a child subreaper, and are reaped as they end, group by group, so
// that the service never takes the exit status of a command it still waits for.

import (
	"errors"
	"sync"
	"syscall"
	"time"
)

const (
	prSetChildSubreaper = 36
	reapEvery           = 2 * time.Second
)

var (
	reaping sync.Mutex
	groups  = map[int]bool{}
)

// becomeSubreaper makes the orphans of the service's commands its children, not init's.
func becomeSubreaper() {
	_, _, _ = syscall.RawSyscall(syscall.SYS_PRCTL, prSetChildSubreaper, 1, 0)
	go func() {
		for {
			time.Sleep(reapEvery)
			reapAll()
		}
	}()
}

// reap follows the process group of a command that ended, and reaps what of it has ended already.
func reap(group int) {
	reaping.Lock()
	groups[group] = true
	reaping.Unlock()
	// What was killed with the group ends at once.
	for range 10 {
		if reapGroup(group) {
			return
		}
		time.Sleep(20 * time.Millisecond)
	}
}

func reapAll() {
	reaping.Lock()
	followed := make([]int, 0, len(groups))
	for group := range groups {
		followed = append(followed, group)
	}
	reaping.Unlock()
	for _, group := range followed {
		reapGroup(group)
	}
}

// reapGroup reaps the ended processes of a group, and forgets the group once none of it is left.
func reapGroup(group int) bool {
	for {
		var status syscall.WaitStatus
		pid, err := syscall.Wait4(-group, &status, syscall.WNOHANG, nil)
		if errors.Is(err, syscall.ECHILD) {
			reaping.Lock()
			delete(groups, group)
			reaping.Unlock()
			return true
		}
		if err != nil || pid <= 0 {
			return false
		}
	}
}
